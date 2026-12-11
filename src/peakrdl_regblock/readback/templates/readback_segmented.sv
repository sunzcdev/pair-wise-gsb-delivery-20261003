{#
  Segmented readback:
    * fast region  -> monolithic-but-small combinational mux, zero extra latency
    * slow region  -> region-local partitioned mux with a retiming cut (+1 cycle)
    * tracker      -> small fixed-size in-order response queue that merges the
                      two latency classes and keeps data/error bound to the
                      originating request.
  Storage depth is a small constant derived from the pipeline window, never
  from the address span of the map or of unused regions.
#}
function automatic bit [{{plan.slow_low_width-1}}:0] seg_sl(bit [{{plan.slow_addr_width-1}}:0] a);
    return a[{{plan.slow_low_width-1}}:0];
endfunction
function automatic bit [{{plan.slow_high_width-1}}:0] seg_sh(bit [{{plan.slow_addr_width-1}}:0] a);
    return a[{{plan.slow_addr_width-1}}:{{plan.slow_low_width}}];
endfunction

localparam logic [{{cpuif.addr_width-1}}:0] SEG_SLOW_LO = {{ SVInt(plan.region.addr_lo, cpuif.addr_width) }};
localparam logic [{{cpuif.addr_width-1}}:0] SEG_SLOW_HI = {{ SVInt(plan.region.addr_hi, cpuif.addr_width) }};
localparam int SEG_TRACK_DEPTH = {{plan.tracker_depth}};
localparam int SEG_TRACK_AW = {{plan.tracker_addr_width}};

logic seg_read_req;
logic seg_slow_hit;
logic [{{plan.slow_addr_width-1}}:0] seg_slow_addr;

{%- if ds.has_external_addressable %}
assign seg_read_req = decoded_req & ~decoded_req_is_wr & ~decoded_req_is_external;
{%- else %}
assign seg_read_req = decoded_req & ~decoded_req_is_wr;
{%- endif %}

always_comb begin
    seg_slow_hit = (decoded_addr >= SEG_SLOW_LO) && (decoded_addr <= SEG_SLOW_HI);
end

// Region-relative address used by the partitioned slow mux.
assign seg_slow_addr = {{plan.slow_addr_width}}'(rd_mux_addr - {{ SVInt(plan.region.addr_lo, cpuif.addr_width) }});

//--------------------------------------------------------------------------
// Fast path: direct combinational readback mux for all non-slow registers.
// This is the same zero-latency structure as the unretimed implementation,
// restricted to the small/fast address group.
//--------------------------------------------------------------------------
logic [{{cpuif.data_width-1}}:0] readback_fast_data_c;
always_comb begin
    automatic logic [{{cpuif.data_width-1}}:0] readback_fast_data_var;
    readback_fast_data_var = '0;
    {{ fast_mux | indent }}
    readback_fast_data_c = readback_fast_data_var;
end

{% if ds.has_external_addressable %}
//--------------------------------------------------------------------------
// External components keep their own combinational readback mux and their
// existing external acknowledgement path.
//--------------------------------------------------------------------------
logic [{{cpuif.data_width-1}}:0] readback_ext_data_c;
always_comb begin
    automatic logic [{{cpuif.data_width-1}}:0] readback_ext_data_var;
    readback_ext_data_var = '0;
    {{ ext_mux | indent }}
    readback_ext_data_c = readback_ext_data_var;
end
{% endif %}

//--------------------------------------------------------------------------
// Slow path stage 1: partitioned combinational mux for the high-fan-in region.
// Address comparisons use only the low partition bits and each bin word is
// driven by only the registers sharing its high partition, which keeps the
// combinational depth well below the monolithic mux.
//--------------------------------------------------------------------------
logic [{{cpuif.data_width-1}}:0] slow_bin_c [{{plan.slow_bin_depth}}];
always_comb begin
    automatic logic [{{cpuif.data_width-1}}:0] slow_bin_var [{{plan.slow_bin_depth}}];
    for(int i=0; i<{{plan.slow_bin_depth}}; i++) slow_bin_var[i] = '0;
    {{ slow_mux | indent }}
    slow_bin_c = slow_bin_var;
end

// Slow path stage 2: retiming cut.  The registered bin file plus registered
// partition address reproduce the proven two-stage fanin retiming topology,
// scoped to the slow region only.
logic [{{cpuif.data_width-1}}:0] slow_bin_rt [{{plan.slow_bin_depth}}];
logic slow_done_rt;
logic slow_err_rt;
logic [{{plan.slow_addr_width-1}}:0] slow_addr_rt;
always_ff {{ get_always_ff_event(cpuif.reset) }} begin
    if({{ get_resetsignal(cpuif.reset) }}) begin
        for(int i=0; i<{{plan.slow_bin_depth}}; i++) slow_bin_rt[i] <= '0;
        slow_done_rt <= '0;
        slow_err_rt <= '0;
        slow_addr_rt <= '0;
    end else begin
        slow_bin_rt <= slow_bin_c;
        slow_done_rt <= seg_read_req & seg_slow_hit;
        slow_err_rt <= decoded_err;
        slow_addr_rt <= seg_slow_addr;
    end
end

logic [{{cpuif.data_width-1}}:0] slow_data_s;
assign slow_data_s = slow_bin_rt[seg_sh(slow_addr_rt)];
logic slow_ack_s;
assign slow_ack_s = slow_done_rt;
logic slow_err_s;
assign slow_err_s = slow_err_rt;

//--------------------------------------------------------------------------
// In-order response merger / tracker.
//
// The tracker is a small fixed-depth slot file (depth derived from the
// pipeline window, independent of the address map).  Each non-bypassed read
// owns one slot in request order and records its route (fast/slow).
//
//  * A fast read while the tracker is empty is delivered combinationally in
//    its request cycle: the small map keeps its original zero-latency, one
//    result per cycle behaviour.
//  * A contending fast read captures its direct-mux payload into its slot at
//    the allocation edge and is served from the slot when it reaches the
//    head.
//  * A slow slot is served from the registered partitioned slow stream
//    (slow_ack_s/slow_data_s/slow_err_s) which is aligned to the same request
//    order by the one-stage slow pipeline.
//
// The head is always the oldest outstanding request, so responses are emitted
// in request order and every data/error pair is bound to its own request.
//--------------------------------------------------------------------------
logic [{{cpuif.data_width-1}}:0] tr_data [SEG_TRACK_DEPTH];
logic tr_err [SEG_TRACK_DEPTH];
logic tr_ready [SEG_TRACK_DEPTH];
logic tr_is_slow [SEG_TRACK_DEPTH];
logic [SEG_TRACK_AW:0] tr_head;
logic [SEG_TRACK_AW:0] tr_tail;
logic [SEG_TRACK_AW:0] tr_count;

// Zero-latency bypass for a fast request when no older response is pending.
logic fast_bypass;
assign fast_bypass = seg_read_req & ~seg_slow_hit & (tr_count == '0);

logic tr_alloc;
assign tr_alloc = seg_read_req & ~fast_bypass;

logic [SEG_TRACK_AW-1:0] tr_alloc_idx;
assign tr_alloc_idx = tr_tail[SEG_TRACK_AW-1:0];

logic tr_head_slow;
assign tr_head_slow = tr_is_slow[tr_head[SEG_TRACK_AW-1:0]];

// The head slot can be retired once its result source is valid:
//  - fast slots carry their captured payload in tr_data;
//  - slow slots are completed by the registered slow pipeline stream.
logic tr_head_ready;
assign tr_head_ready = tr_ready[tr_head[SEG_TRACK_AW-1:0]]
                       & (tr_head_slow ? slow_ack_s : 1'b1);

logic tr_ack;
assign tr_ack = (tr_count != '0) && tr_head_ready;

always_ff {{ get_always_ff_event(cpuif.reset) }} begin
    if({{ get_resetsignal(cpuif.reset) }}) begin
        for(int i=0; i<SEG_TRACK_DEPTH; i++) begin
            tr_data[i] <= '0;
            tr_err[i] <= '0;
            tr_ready[i] <= '0;
            tr_is_slow[i] <= '0;
        end
        tr_head <= '0;
        tr_tail <= '0;
        tr_count <= '0;
    end else begin
        if(tr_ack) begin
            tr_ready[tr_head[SEG_TRACK_AW-1:0]] <= 1'b0;
            tr_is_slow[tr_head[SEG_TRACK_AW-1:0]] <= 1'b0;
            tr_head <= tr_head + 1'b1;
        end

        if(tr_alloc) begin
            tr_ready[tr_alloc_idx] <= 1'b1;
            tr_is_slow[tr_alloc_idx] <= seg_slow_hit;
            tr_err[tr_alloc_idx] <= decoded_err;
            if(~seg_slow_hit) begin
                // Contending fast request: stage the direct mux result.
                tr_data[tr_alloc_idx] <= readback_fast_data_c;
            end
            // Slow slots receive their payload from the registered slow
            // stream when the head is retired; tr_data is unused for them.
            tr_tail <= tr_tail + 1'b1;
        end

        case({tr_alloc, tr_ack})
            2'b10:   tr_count <= tr_count + 1'b1;
            2'b01:   tr_count <= tr_count - 1'b1;
            default: tr_count <= tr_count;
        endcase
    end
end

logic seg_internal_done;
assign seg_internal_done = fast_bypass | tr_ack;

// Error identity follows the same source selection as the data.
logic seg_read_err;
always_comb begin
    if(fast_bypass) begin
        seg_read_err = decoded_err;
    end else if(tr_head_slow) begin
        seg_read_err = slow_err_s;
    end else begin
        seg_read_err = tr_err[tr_head[SEG_TRACK_AW-1:0]];
    end
end

always_comb begin
    readback_data = '0;
    {%- if ds.has_external_addressable %}
    if(readback_external_rd_ack) begin
        // External completion owns the port while its ack is asserted.
        readback_data = readback_ext_data_c;
    end else
    {%- endif %}
    if(fast_bypass) begin
        readback_data = readback_fast_data_c;
    end else if(tr_head_slow) begin
        readback_data = slow_data_s;
    end else begin
        readback_data = tr_data[tr_head[SEG_TRACK_AW-1:0]];
    end
end

assign readback_done = seg_internal_done;
{%- if ds.err_if_bad_addr or ds.err_if_bad_rw %}
assign readback_err = seg_read_err;
{%- else %}
assign readback_err = '0;
{%- endif %}

