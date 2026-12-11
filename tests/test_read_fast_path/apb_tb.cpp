#include "Vregblock.h"
#include "verilated.h"
#include <cstdio>
#include <cstdint>
#include <vector>
#include <string>

double sc_time_stamp() { return 0.0; }
static Vregblock* top;
static int cyc = 0;
static int failures = 0;

static void eval() { top->eval(); }
static void posedge() { top->clk = 1; top->eval(); ++cyc; }
static void negedge() { top->clk = 0; top->eval(); }

static void drive(uint8_t sel, uint8_t en, uint8_t wr, uint32_t addr,
                  uint32_t wdata, uint32_t strb) {
    top->s_apb_psel = sel;
    top->s_apb_penable = en;
    top->s_apb_pwrite = wr;
    top->s_apb_pprot = 0;
    top->s_apb_paddr = addr & 0x1FFu;
    top->s_apb_pwdata = wdata;
    top->s_apb_pstrb = strb & 0xFu;
}
static void idle_bus() { drive(0,0,0,0,0,0); }

struct ApbRsp { bool err; uint32_t data; int waits; };

static ApbRsp apb_xfer(bool write, uint32_t addr, uint32_t wdata) {
    negedge();
    drive(1, 0, write ? 1 : 0, addr, wdata, 0xF); // setup phase
    eval();
    posedge();                                     // setup rising edge
    negedge();
    drive(1, 1, write ? 1 : 0, addr, wdata, 0xF); // access phase
    eval();
    posedge();                                     // access rising edge
    int waits = 0;
    while (!top->s_apb_pready && waits < 10) {
        ++waits;
        negedge(); eval(); posedge();
    }
    ApbRsp r{(bool)top->s_apb_pslverr, top->s_apb_prdata, waits};
    negedge();
    idle_bus(); eval();
    posedge();
    negedge();
    return r;
}

static void check(bool cond, const std::string& msg) {
    if (!cond) { printf("APB_CHECK_FAIL: %s (cyc=%d pready=%d err=%d data=%08x)\n",
                        msg.c_str(), cyc, (int)top->s_apb_pready,
                        (int)top->s_apb_pslverr, top->s_apb_prdata); ++failures; }
}

int main(int argc, char** argv) {
    Verilated::commandArgs(argc, argv);
    top = new Vregblock;
    top->clk = 0; idle_bus(); top->rst = 1; eval();
    for (int i=0;i<6;i++){ negedge(); eval(); posedge(); }
    top->rst = 0;
    for (int i=0;i<2;i++){ negedge(); eval(); posedge(); }

    // Program slow array.
    for (int i=0;i<32;i++) {
        ApbRsp r = apb_xfer(true, 0x100 + 4u*i, 0x5A000000u + (uint32_t)i);
        check(!r.err, "slow write err");
        check(top->s_apb_pslverr == 0, "slow write pslverr");
    }
    printf("APB program done cyc=%d failures=%d\n", cyc, failures);

    // Fast read-only group (zero-latency path).
    struct FE { uint32_t addr, data; };
    std::vector<FE> fasts = {{0x0,0xF0000001u},{0x4,0xF0000002u},{0x8,0xF0000004u},{0xC,0xF0000008u}};
    for (auto &f : fasts) {
        ApbRsp r = apb_xfer(false, f.addr, 0);
        printf("APB_FAST addr=%02x waits=%d err=%d data=%08x\n", f.addr, r.waits, r.err, r.data);
        check(!r.err && r.data==f.data, "fast read data/err");
    }

    // Slow array reads.
    for (int i=0;i<32;i++) {
        uint32_t a = 0x100 + 4u*i, exp = 0x5A000000u + (uint32_t)i;
        ApbRsp r = apb_xfer(false, a, 0);
        if (i < 4 || i == 31)
            printf("APB_SLOW i=%02d addr=%03x waits=%d err=%d data=%08x\n", i, a, r.waits, r.err, r.data);
        check(!r.err && r.data==exp, "slow read data/err");
    }

    // Illegal WORD-aligned addresses (APB aligns low bits).
    uint32_t ill[] = {0x10, 0x20, 0x80, 0x180, 0x184, 0x1FC};
    for (uint32_t a : ill) {
        ApbRsp r = apb_xfer(false, a, 0);
        printf("APB_ILL addr=%03x waits=%d err=%d data=%08x\n", a, r.waits, r.err, r.data);
        check(r.err && r.data==0, "illegal read err/data");
    }

    // Adjacent mixed sequence over APB (serialized, identity per transfer).
    struct Op { uint32_t addr, data; int err; };
    std::vector<Op> mix = {
        {0x00,0xF0000001u,0},{0x100,0x5A000000u,0},{0x04,0xF0000002u,0},
        {0x104,0x5A000001u,0},{0x10,0x00000000u,1},{0x108,0x5A000002u,0},
        {0x08,0xF0000004u,0},{0x180,0x00000000u,1},{0x10C,0x5A000003u,0},
        {0x0C,0xF0000008u,0},{0x17C,0x5A00001Fu,0},{0x1FC,0x00000000u,1},
        {0x100,0x5A000000u,0},{0x00,0xF0000001u,0},{0x17C,0x5A00001Fu,0},
        {0x0C,0xF0000008u,0}
    };
    for (size_t i=0;i<mix.size();++i) {
        ApbRsp r = apb_xfer(false, mix[i].addr, 0);
        bool ok = (r.err == mix[i].err) && (r.data == mix[i].data);
        printf("APB_MIX[%02zu] addr=%03x waits=%d got err=%d data=%08x exp err=%d data=%08x %s\n",
               i, mix[i].addr, r.waits, r.err, r.data, mix[i].err, mix[i].data, ok?"OK":"MISMATCH");
        check(ok, "apb mixed identity");
    }

    if (failures == 0) { printf("APB_PASS\n"); return 0; }
    printf("APB_FAIL failures=%d\n", failures);
    return 1;
}