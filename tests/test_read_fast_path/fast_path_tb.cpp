// Cycle-accurate trace testbench for the generated regblock (passthrough CPUIF).
// Sampling convention: at the start of each cycle the scheduler drives the
// cycle's inputs, evaluates the combinational logic with clk=0 and samples
// the response strobes BEFORE the rising edge.  A zero-latency read therefore
// produces its RSP on the REQ cycle; a one-stage-retimed read produces it on
// REQ cycle + 1.  The rising edge then advances all sequential state.
#include "Vregblock.h"
#include "verilated.h"
#include <cstdio>
#include <cstdint>
#include <vector>

double sc_time_stamp() { return 0.0; }

static Vregblock* top;
static int cyc = 0;

static void clk_edge(int level) {
    top->clk = level;
    top->eval();
}
static void cycle_tick() {
    // rising edge captures state, then return clock low for the next cycle
    clk_edge(1);
    clk_edge(0);
    ++cyc;
}

static void inputs_idle() {
    top->s_cpuif_req = 0;
    top->s_cpuif_req_is_wr = 0;
    top->s_cpuif_addr = 0;
    top->s_cpuif_wr_data = 0;
    top->s_cpuif_wr_biten = 0;
}

// Apply the cycle's request, settle combinational logic, sample trace.
static void apply_and_sample(int id, int is_wr, uint32_t addr, uint32_t wdata,
                            uint32_t biten, bool record_req) {
    top->s_cpuif_req = 1;
    top->s_cpuif_req_is_wr = is_wr ? 1 : 0;
    top->s_cpuif_addr = addr & 0x1FFu;
    top->s_cpuif_wr_data = wdata;
    top->s_cpuif_wr_biten = biten;
    top->eval(); // settle combinational outputs at clk=0
    if (record_req) {
        printf("REQ %d %d %d %08x\n", id, cyc, is_wr, addr & 0x1FFu);
    }
    printf("T %d %d %d %08x %d %d %d\n", cyc,
           (int)top->s_cpuif_rd_ack, (int)top->s_cpuif_rd_err,
           top->s_cpuif_rd_data,
           (int)top->s_cpuif_wr_ack,
           (int)top->s_cpuif_req_stall_rd,
           (int)top->s_cpuif_req_stall_wr);
    if (top->s_cpuif_rd_ack) {
        printf("RSP %d %d %d %08x\n", id, cyc, (int)top->s_cpuif_rd_err,
               top->s_cpuif_rd_data);
    }
}

static void sample_idle() {
    inputs_idle();
    top->eval();
    printf("T %d %d %d %08x %d %d %d\n", cyc,
           (int)top->s_cpuif_rd_ack, (int)top->s_cpuif_rd_err,
           top->s_cpuif_rd_data,
           (int)top->s_cpuif_wr_ack,
           (int)top->s_cpuif_req_stall_rd,
           (int)top->s_cpuif_req_stall_wr);
    if (top->s_cpuif_rd_ack) {
        printf("RSP -1 %d %d %08x\n", cyc, (int)top->s_cpuif_rd_err,
               top->s_cpuif_rd_data);
    }
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    top = new Vregblock;
    top->clk = 0;
    inputs_idle();
    top->rst = 1;
    top->eval();

    int req_id = 0;

    // Reset (synchronous active-high).
    for (int i = 0; i < 6; ++i) { sample_idle(); cycle_tick(); }
    top->rst = 0;
    for (int i = 0; i < 2; ++i) { sample_idle(); cycle_tick(); }

    // Program the 32 slow registers with a deterministic pattern.  Writes are
    // acked combinationally; one write per cycle with an idle cycle between.
    printf("PHASE program cyc=%d\n", cyc);
    for (int i = 0; i < 32; ++i) {
        uint32_t addr = 0x100u + 4u * (uint32_t)i;
        uint32_t data = 0x5A000000u + (uint32_t)i;
        apply_and_sample(req_id++, 1, addr, data, 0xFFFFFFFFu, false);
        cycle_tick();
        sample_idle();
        cycle_tick();
    }

    // Phase A: pure fast-group continuous reads (4 registers repeated).
    printf("PHASE fast_burst cyc=%d\n", cyc);
    for (int i = 0; i < 16; ++i) {
        static const uint32_t fa[4] = {0x00, 0x04, 0x08, 0x0C};
        apply_and_sample(req_id++, 0, fa[i & 3], 0, 0, true);
        cycle_tick();
    }
    for (int i = 0; i < 4; ++i) { sample_idle(); cycle_tick(); }

    // Phase B: pure slow-array continuous reads.
    printf("PHASE slow_burst cyc=%d\n", cyc);
    for (int i = 0; i < 32; ++i) {
        uint32_t addr = 0x100u + 4u * (uint32_t)i;
        apply_and_sample(req_id++, 0, addr, 0, 0, true);
        cycle_tick();
    }
    for (int i = 0; i < 4; ++i) { sample_idle(); cycle_tick(); }

    // Phase C: adversarial mixed sequence (fast/slow/illegal adjacency).
    printf("PHASE mixed cyc=%d\n", cyc);
    const uint32_t mix_addr[16] = {
        0x00, 0x100, 0x04, 0x104, 0x10, 0x108, 0x08, 0x180,
        0x10C, 0x0C, 0x17C, 0x17F, 0x100, 0x00, 0x17C, 0x0C
    };
    for (int i = 0; i < 16; ++i) {
        apply_and_sample(req_id++, 0, mix_addr[i], 0, 0, true);
        cycle_tick();
    }
    for (int i = 0; i < 6; ++i) { sample_idle(); cycle_tick(); }

    printf("TRACE_DONE cycles=%d\n", cyc);
    delete top;
    return 0;
}