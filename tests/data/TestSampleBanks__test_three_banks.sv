/* verilator lint_off WIDTH */

`timescale 1 ns / 100 ps


package fp;
  let MAX(A, B) = ((A > B) ? A : B);
  let MIN(A, B) = ((A > B) ? B : A);
  let ABS(A) = (($signed(A) >= 0) ? A : -$signed(A));
  let FABS(A) = ((A >= 0.0) ? A : -A);

  let EXP_OFFSET(NX) = (2**(NX - 1) - 1);
endpackage

// This in theory should be a typedef within the FPU interface, but then
// many HDL tools do not support hierarchical type dereferencing.
`define IEEE754(NX, NM) \
struct packed { \
  logic  sign; \
  logic [NX - 1: 0] exp; \
  logic [NM - 1: 0] mant; \
  }


// PyXHDL support functions.

package pyxhdl;

  function automatic bit float_equal(real value, real ref_value, real eps);
    real toll = fp::MAX(fp::FABS(value), fp::FABS(ref_value)) * eps;

    begin
      float_equal = (fp::FABS(value - ref_value) < toll) ? 1'b1 : 1'b0;
    end
  endfunction
endpackage



// Entity "SampleBanks3" is "SampleBanks3" with:
// 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
// 	kwargs={}
module SampleBanks3(CLK, RST_N, PUSH, PUSH_BANK, PUSH_DATA, PURGE, PURGE_BANK, RD_READY, RD_DATA, RD_BANK, RD_VALID, BANK_HEAD, BANK_DATA, BANK_COUNT, BANK_VALID, BANK_FULL, PUSHED, PURGED, DROPPED);
  input logic CLK;
  input logic RST_N;
  input logic PUSH;
  input logic [1: 0] PUSH_BANK;
  input logic [7: 0] PUSH_DATA;
  input logic PURGE;
  input logic [1: 0] PURGE_BANK;
  input logic RD_READY;
  output logic [7: 0] RD_DATA;
  output logic [1: 0] RD_BANK;
  output logic RD_VALID;
  output logic [7: 0] BANK_HEAD[3];
  output logic [7: 0] BANK_DATA[3][4];
  output logic [2: 0] BANK_COUNT[3];
  output logic [2: 0] BANK_VALID;
  output logic [2: 0] BANK_FULL;
  output logic [2: 0] PUSHED;
  output logic [2: 0] PURGED;
  output logic DROPPED;
  SampleBanks SampleBanks_1(
    .CLK(CLK),
    .RST_N(RST_N),
    .PUSH(PUSH),
    .PUSH_BANK(PUSH_BANK),
    .PUSH_DATA(PUSH_DATA),
    .PURGE(PURGE),
    .PURGE_BANK(PURGE_BANK),
    .RD_READY(RD_READY),
    .RD_DATA(RD_DATA),
    .RD_BANK(RD_BANK),
    .RD_VALID(RD_VALID),
    .BANK_HEAD(BANK_HEAD),
    .BANK_DATA(BANK_DATA),
    .BANK_COUNT(BANK_COUNT),
    .BANK_VALID(BANK_VALID),
    .BANK_FULL(BANK_FULL),
    .PUSHED(PUSHED),
    .PURGED(PURGED),
    .DROPPED(DROPPED)
  );
endmodule
// Entity "SampleBanks" is "SampleBanks" with:
// 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
// 	kwargs={}
module SampleBanks(CLK, RST_N, PUSH, PUSH_BANK, PUSH_DATA, PURGE, PURGE_BANK, RD_READY, RD_DATA, RD_BANK, RD_VALID, BANK_HEAD, BANK_DATA, BANK_COUNT, BANK_VALID, BANK_FULL, PUSHED, PURGED, DROPPED);
  input logic CLK;
  input logic RST_N;
  input logic PUSH;
  input logic [1: 0] PUSH_BANK;
  input logic [7: 0] PUSH_DATA;
  input logic PURGE;
  input logic [1: 0] PURGE_BANK;
  input logic RD_READY;
  output logic [7: 0] RD_DATA;
  output logic [1: 0] RD_BANK;
  output logic RD_VALID;
  output logic [7: 0] BANK_HEAD[3];
  output logic [7: 0] BANK_DATA[3][4];
  output logic [2: 0] BANK_COUNT[3];
  output logic [2: 0] BANK_VALID;
  output logic [2: 0] BANK_FULL;
  output logic [2: 0] PUSHED;
  output logic [2: 0] PURGED;
  output logic DROPPED;
  logic [7: 0] data[3][4];
  logic [2: 0] count[3];
  assign BANK_HEAD[0] = data[0][0];
  assign BANK_DATA[0][0] = data[0][0];
  assign BANK_DATA[0][1] = data[0][1];
  assign BANK_DATA[0][2] = data[0][2];
  assign BANK_DATA[0][3] = data[0][3];
  assign BANK_COUNT[0] = count[0];
  assign BANK_VALID[0] = 1'(count[0] != 3'd0);
  assign BANK_FULL[0] = 1'(count[0] == 3'd4);
  assign BANK_HEAD[1] = data[1][0];
  assign BANK_DATA[1][0] = data[1][0];
  assign BANK_DATA[1][1] = data[1][1];
  assign BANK_DATA[1][2] = data[1][2];
  assign BANK_DATA[1][3] = data[1][3];
  assign BANK_COUNT[1] = count[1];
  assign BANK_VALID[1] = 1'(count[1] != 3'd0);
  assign BANK_FULL[1] = 1'(count[1] == 3'd4);
  assign BANK_HEAD[2] = data[2][0];
  assign BANK_DATA[2][0] = data[2][0];
  assign BANK_DATA[2][1] = data[2][1];
  assign BANK_DATA[2][2] = data[2][2];
  assign BANK_DATA[2][3] = data[2][3];
  assign BANK_COUNT[2] = count[2];
  assign BANK_VALID[2] = 1'(count[2] != 3'd0);
  assign BANK_FULL[2] = 1'(count[2] == 3'd4);
  always_ff @(posedge CLK)
  update : begin
    automatic logic [2: 0] push_sel;
    automatic logic [2: 0] purge_sel;
    if (RST_N != 1'(1)) begin
      count[0] <= 3'd0;
      data[0][0] <= 8'(0);
      data[0][1] <= 8'(0);
      data[0][2] <= 8'(0);
      data[0][3] <= 8'(0);
      count[1] <= 3'd0;
      data[1][0] <= 8'(0);
      data[1][1] <= 8'(0);
      data[1][2] <= 8'(0);
      data[1][3] <= 8'(0);
      count[2] <= 3'd0;
      data[2][0] <= 8'(0);
      data[2][1] <= 8'(0);
      data[2][2] <= 8'(0);
      data[2][3] <= 8'(0);
      push_sel = 3'(0);
      purge_sel = 3'(0);
      PUSHED <= 3'(0);
      PURGED <= 3'(0);
      DROPPED <= 1'(0);
      RD_DATA <= 8'(0);
      RD_BANK <= 2'd0;
      RD_VALID <= 1'(0);
    end else begin
      PUSHED <= 3'(0);
      PURGED <= 3'(0);
      push_sel = 3'(0);
      purge_sel = 3'(0);
      if ((PURGE == 1'(1)) && (PURGE_BANK == 2'd0)) begin
        count[0] <= 3'd0;
        data[0][0] <= 8'(0);
        data[0][1] <= 8'(0);
        data[0][2] <= 8'(0);
        data[0][3] <= 8'(0);
        PURGED[0] <= 1'(1);
        purge_sel[0] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd0)) begin
          data[0][0] <= PUSH_DATA;
          count[0] <= 3'd1;
          PUSHED[0] <= 1'(1);
          push_sel[0] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd0)) begin
        data[0][3] <= data[0][2];
        data[0][2] <= data[0][1];
        data[0][1] <= data[0][0];
        data[0][0] <= PUSH_DATA;
        if (count[0] != 3'd4) begin
          count[0] <= count[0] + 1;
        end
        PUSHED[0] <= 1'(1);
        push_sel[0] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 2'd1)) begin
        count[1] <= 3'd0;
        data[1][0] <= 8'(0);
        data[1][1] <= 8'(0);
        data[1][2] <= 8'(0);
        data[1][3] <= 8'(0);
        PURGED[1] <= 1'(1);
        purge_sel[1] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd1)) begin
          data[1][0] <= PUSH_DATA;
          count[1] <= 3'd1;
          PUSHED[1] <= 1'(1);
          push_sel[1] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd1)) begin
        data[1][3] <= data[1][2];
        data[1][2] <= data[1][1];
        data[1][1] <= data[1][0];
        data[1][0] <= PUSH_DATA;
        if (count[1] != 3'd4) begin
          count[1] <= count[1] + 1;
        end
        PUSHED[1] <= 1'(1);
        push_sel[1] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 2'd2)) begin
        count[2] <= 3'd0;
        data[2][0] <= 8'(0);
        data[2][1] <= 8'(0);
        data[2][2] <= 8'(0);
        data[2][3] <= 8'(0);
        PURGED[2] <= 1'(1);
        purge_sel[2] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd2)) begin
          data[2][0] <= PUSH_DATA;
          count[2] <= 3'd1;
          PUSHED[2] <= 1'(1);
          push_sel[2] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 2'd2)) begin
        data[2][3] <= data[2][2];
        data[2][2] <= data[2][1];
        data[2][1] <= data[2][0];
        data[2][0] <= PUSH_DATA;
        if (count[2] != 3'd4) begin
          count[2] <= count[2] + 1;
        end
        PUSHED[2] <= 1'(1);
        push_sel[2] = 1'(1);
      end
      DROPPED <= 1'(((PUSH == 1'(1)) && (push_sel == 3'(0))) || ((PURGE == 1'(1)) && (purge_sel == 3'(0))));
      if ((PUSH == 1'(1)) && (push_sel != 3'(0)) && ((RD_VALID == 1'(0)) || (RD_READY == 1'(1)))) begin
        RD_DATA <= PUSH_DATA;
        RD_BANK <= PUSH_BANK;
        RD_VALID <= 1'(1);
      end else if (RD_READY == 1'(1)) begin
        RD_VALID <= 1'(0);
      end
    end
  end
endmodule
