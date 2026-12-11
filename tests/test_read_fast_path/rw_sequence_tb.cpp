// Directed cycle-accurate check of read/write interleavings on the segmented
// fast/slow read path (passthrough CPUIF, err_if_bad_addr enabled).
//
// Covers the orderings the mixed-read trace does not:
//   * slow read response immediately followed by a short (fast) read request
//   * a write presented right after a read (must be stalled one cycle, then
//     accepted; the write data must land in the addressed register)
//   * an illegal address terminating between valid neighbours: it must return
//     err=1 and data=0, never the neighbouring register's value
//   * an illegal address inside the slow region window: same identity rules,
//     delivered through the retimed slow stream
//
// Sampling convention matches fast_path_tb.cpp: inputs are driven and
// combinational outputs are sampled before the rising edge of each cycle.
#include "Vregblock.h"
#include "verilated.h"
#include <cstdio>
#include <cstdint>

double sc_time_stamp() { return 0.0; }

static Vregblock* top;
static int cyc = 0;
static int failures = 0;

static void clk_edge(int level) {
    top->clk = level;
    top->eval();
}
static void cycle_tick() {
    clk_edge(1);
    clk_edge(0);
    ++cyc;
}

static void drive(int req, int is_wr, uint32_t addr, uint32_t wdata) {
    top->s_cpuif_req = req;
    top->s_cpuif_req_is_wr = is_wr;
    top->s_cpuif_addr = addr & 0x1FFu;
    top->s_cpuif_wr_data = wdata;
    top->s_cpuif_wr_biten = 0xFFFFFFFFu;
    top->eval();
}

static void expect_rd(const char* tag, int ack, uint32_t data, int err) {
    if ((int)top->s_cpuif_rd_ack != ack ||
        (ack && (top->s_cpuif_rd_data != data || (int)top->s_cpuif_rd_err != err))) {
        printf("RW_FAIL %s cyc=%d: rd_ack=%d data=%08x err=%d, expected ack=%d data=%08x err=%d\n",
               tag, cyc, (int)top->s_cpuif_rd_ack, top->s_cpuif_rd_data,
               (int)top->s_cpuif_rd_err, ack, data, err);
        ++failures;
    }
}

static void expect_wr(const char* tag, int ack) {
    if ((int)top->s_cpuif_wr_ack != ack) {
        printf("RW_FAIL %s cyc=%d: wr_ack=%d, expected %d\n",
               tag, cyc, (int)top->s_cpuif_wr_ack, ack);
        ++failures;
    }
}

static void expect_stall_wr(const char* tag, int stall) {
    if ((int)top->s_cpuif_req_stall_wr != stall) {
        printf("RW_FAIL %s cyc=%d: stall_wr=%d, expected %d\n",
               tag, cyc, (int)top->s_cpuif_req_stall_wr, stall);
        ++failures;
    }
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    top = new Vregblock;
    top->clk = 0;
    drive(0, 0, 0, 0);
    top->rst = 1;
    top->eval();
    for (int i = 0; i < 6; ++i) cycle_tick();
    top->rst = 0;
    for (int i = 0; i < 2; ++i) cycle_tick();

    // Program slow reg 0 and slow reg 1 via the slow-region write path.
    drive(1, 1, 0x100, 0xAAAA0000u); expect_wr("prog0", 1); cycle_tick();
    drive(0, 0, 0, 0); cycle_tick();
    drive(1, 1, 0x104, 0xBBBB0001u); expect_wr("prog1", 1); cycle_tick();
    drive(0, 0, 0, 0); cycle_tick();

    // N: slow read. No response in the request cycle.
    drive(1, 0, 0x100, 0); expect_rd("slow_req", 0, 0, 0); cycle_tick();
    // N+1: slow response (data/err of the slow request) while a new fast read
    // is presented. The fast read must NOT be answered with the slow data.
    drive(1, 0, 0x00, 0); expect_rd("slow_rsp", 1, 0xAAAA0000u, 0); cycle_tick();
    // N+2: the fast read's own response now. Also present a write: it must be
    // stalled for one cycle since a read was accepted on the previous cycle.
    drive(1, 1, 0x108, 0xCCCC0002u);
    expect_rd("fast_after_slow", 1, 0xF0000001u, 0);
    expect_stall_wr("wr_stalled", 1);
    expect_wr("wr_not_yet", 0);
    cycle_tick();
    // N+3: stall released, the held write is accepted.
    drive(1, 1, 0x108, 0xCCCC0002u);
    expect_stall_wr("wr_released", 0);
    expect_wr("wr_accepted", 1);
    cycle_tick();
    // N+4: fast read, zero-latency bypass again.
    drive(1, 0, 0x04, 0); expect_rd("fast_bypass", 1, 0xF0000002u, 0); cycle_tick();
    // N+5: read back the register written above (slow region, +1 cycle).
    drive(1, 0, 0x108, 0); expect_rd("wrdata_req", 0, 0, 0); cycle_tick();
    // N+6: written data returned, and an illegal fast address is presented.
    drive(1, 0, 0x80, 0); expect_rd("wrdata_rsp", 1, 0xCCCC0002u, 0); cycle_tick();
    // N+7: the illegal address terminates with err=1 and data=0 - not the
    // neighbouring valid registers' values (0x0C fast / 0x100 slow).
    drive(0, 0, 0, 0); expect_rd("illegal_fast", 1, 0x00000000u, 1); cycle_tick();
    // N+8: illegal sub-word address inside the slow region window.
    drive(1, 0, 0x101, 0); expect_rd("illegal_slow_req", 0, 0, 0); cycle_tick();
    // N+9: terminates through the slow stream with err=1, data=0.
    drive(0, 0, 0, 0); expect_rd("illegal_slow_rsp", 1, 0x00000000u, 1); cycle_tick();

    for (int i = 0; i < 4; ++i) { drive(0, 0, 0, 0); cycle_tick(); }

    if (failures == 0) {
        printf("RW_PASS cycles=%d\n", cyc);
    } else {
        printf("RW_CHECK_FAIL failures=%d\n", failures);
    }
    delete top;
    return failures == 0 ? 0 : 1;
}
