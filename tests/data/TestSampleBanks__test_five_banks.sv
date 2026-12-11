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



// Entity "SampleBanks5" is "SampleBanks5" with:
// 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
// 	kwargs={}
module SampleBanks5(CLK, RST_N, PUSH, PUSH_BANK, PUSH_DATA, PURGE, PURGE_BANK, RD_READY, RD_DATA, RD_BANK, RD_VALID, BANK_HEAD, BANK_DATA, BANK_COUNT, BANK_VALID, BANK_FULL, PUSHED, PURGED, DROPPED);
  input logic CLK;
  input logic RST_N;
  input logic PUSH;
  input logic [2: 0] PUSH_BANK;
  input logic [15: 0] PUSH_DATA;
  input logic PURGE;
  input logic [2: 0] PURGE_BANK;
  input logic RD_READY;
  output logic [15: 0] RD_DATA;
  output logic [2: 0] RD_BANK;
  output logic RD_VALID;
  output logic [15: 0] BANK_HEAD[5];
  output logic [15: 0] BANK_DATA[5][8];
  output logic [3: 0] BANK_COUNT[5];
  output logic [4: 0] BANK_VALID;
  output logic [4: 0] BANK_FULL;
  output logic [4: 0] PUSHED;
  output logic [4: 0] PURGED;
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
// 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
// 	kwargs={}
module SampleBanks(CLK, RST_N, PUSH, PUSH_BANK, PUSH_DATA, PURGE, PURGE_BANK, RD_READY, RD_DATA, RD_BANK, RD_VALID, BANK_HEAD, BANK_DATA, BANK_COUNT, BANK_VALID, BANK_FULL, PUSHED, PURGED, DROPPED);
  input logic CLK;
  input logic RST_N;
  input logic PUSH;
  input logic [2: 0] PUSH_BANK;
  input logic [15: 0] PUSH_DATA;
  input logic PURGE;
  input logic [2: 0] PURGE_BANK;
  input logic RD_READY;
  output logic [15: 0] RD_DATA;
  output logic [2: 0] RD_BANK;
  output logic RD_VALID;
  output logic [15: 0] BANK_HEAD[5];
  output logic [15: 0] BANK_DATA[5][8];
  output logic [3: 0] BANK_COUNT[5];
  output logic [4: 0] BANK_VALID;
  output logic [4: 0] BANK_FULL;
  output logic [4: 0] PUSHED;
  output logic [4: 0] PURGED;
  output logic DROPPED;
  logic [15: 0] data[5][8];
  logic [3: 0] count[5];
  assign BANK_HEAD[0] = data[0][0];
  assign BANK_DATA[0][0] = data[0][0];
  assign BANK_DATA[0][1] = data[0][1];
  assign BANK_DATA[0][2] = data[0][2];
  assign BANK_DATA[0][3] = data[0][3];
  assign BANK_DATA[0][4] = data[0][4];
  assign BANK_DATA[0][5] = data[0][5];
  assign BANK_DATA[0][6] = data[0][6];
  assign BANK_DATA[0][7] = data[0][7];
  assign BANK_COUNT[0] = count[0];
  assign BANK_VALID[0] = 1'(count[0] != 4'd0);
  assign BANK_FULL[0] = 1'(count[0] == 4'd8);
  assign BANK_HEAD[1] = data[1][0];
  assign BANK_DATA[1][0] = data[1][0];
  assign BANK_DATA[1][1] = data[1][1];
  assign BANK_DATA[1][2] = data[1][2];
  assign BANK_DATA[1][3] = data[1][3];
  assign BANK_DATA[1][4] = data[1][4];
  assign BANK_DATA[1][5] = data[1][5];
  assign BANK_DATA[1][6] = data[1][6];
  assign BANK_DATA[1][7] = data[1][7];
  assign BANK_COUNT[1] = count[1];
  assign BANK_VALID[1] = 1'(count[1] != 4'd0);
  assign BANK_FULL[1] = 1'(count[1] == 4'd8);
  assign BANK_HEAD[2] = data[2][0];
  assign BANK_DATA[2][0] = data[2][0];
  assign BANK_DATA[2][1] = data[2][1];
  assign BANK_DATA[2][2] = data[2][2];
  assign BANK_DATA[2][3] = data[2][3];
  assign BANK_DATA[2][4] = data[2][4];
  assign BANK_DATA[2][5] = data[2][5];
  assign BANK_DATA[2][6] = data[2][6];
  assign BANK_DATA[2][7] = data[2][7];
  assign BANK_COUNT[2] = count[2];
  assign BANK_VALID[2] = 1'(count[2] != 4'd0);
  assign BANK_FULL[2] = 1'(count[2] == 4'd8);
  assign BANK_HEAD[3] = data[3][0];
  assign BANK_DATA[3][0] = data[3][0];
  assign BANK_DATA[3][1] = data[3][1];
  assign BANK_DATA[3][2] = data[3][2];
  assign BANK_DATA[3][3] = data[3][3];
  assign BANK_DATA[3][4] = data[3][4];
  assign BANK_DATA[3][5] = data[3][5];
  assign BANK_DATA[3][6] = data[3][6];
  assign BANK_DATA[3][7] = data[3][7];
  assign BANK_COUNT[3] = count[3];
  assign BANK_VALID[3] = 1'(count[3] != 4'd0);
  assign BANK_FULL[3] = 1'(count[3] == 4'd8);
  assign BANK_HEAD[4] = data[4][0];
  assign BANK_DATA[4][0] = data[4][0];
  assign BANK_DATA[4][1] = data[4][1];
  assign BANK_DATA[4][2] = data[4][2];
  assign BANK_DATA[4][3] = data[4][3];
  assign BANK_DATA[4][4] = data[4][4];
  assign BANK_DATA[4][5] = data[4][5];
  assign BANK_DATA[4][6] = data[4][6];
  assign BANK_DATA[4][7] = data[4][7];
  assign BANK_COUNT[4] = count[4];
  assign BANK_VALID[4] = 1'(count[4] != 4'd0);
  assign BANK_FULL[4] = 1'(count[4] == 4'd8);
  always_ff @(posedge CLK)
  update : begin
    automatic logic [4: 0] push_sel;
    automatic logic [4: 0] purge_sel;
    if (RST_N != 1'(1)) begin
      count[0] <= 4'd0;
      data[0][0] <= 16'(0);
      data[0][1] <= 16'(0);
      data[0][2] <= 16'(0);
      data[0][3] <= 16'(0);
      data[0][4] <= 16'(0);
      data[0][5] <= 16'(0);
      data[0][6] <= 16'(0);
      data[0][7] <= 16'(0);
      count[1] <= 4'd0;
      data[1][0] <= 16'(0);
      data[1][1] <= 16'(0);
      data[1][2] <= 16'(0);
      data[1][3] <= 16'(0);
      data[1][4] <= 16'(0);
      data[1][5] <= 16'(0);
      data[1][6] <= 16'(0);
      data[1][7] <= 16'(0);
      count[2] <= 4'd0;
      data[2][0] <= 16'(0);
      data[2][1] <= 16'(0);
      data[2][2] <= 16'(0);
      data[2][3] <= 16'(0);
      data[2][4] <= 16'(0);
      data[2][5] <= 16'(0);
      data[2][6] <= 16'(0);
      data[2][7] <= 16'(0);
      count[3] <= 4'd0;
      data[3][0] <= 16'(0);
      data[3][1] <= 16'(0);
      data[3][2] <= 16'(0);
      data[3][3] <= 16'(0);
      data[3][4] <= 16'(0);
      data[3][5] <= 16'(0);
      data[3][6] <= 16'(0);
      data[3][7] <= 16'(0);
      count[4] <= 4'd0;
      data[4][0] <= 16'(0);
      data[4][1] <= 16'(0);
      data[4][2] <= 16'(0);
      data[4][3] <= 16'(0);
      data[4][4] <= 16'(0);
      data[4][5] <= 16'(0);
      data[4][6] <= 16'(0);
      data[4][7] <= 16'(0);
      push_sel = 5'(0);
      purge_sel = 5'(0);
      PUSHED <= 5'(0);
      PURGED <= 5'(0);
      DROPPED <= 1'(0);
      RD_DATA <= 16'(0);
      RD_BANK <= 3'd0;
      RD_VALID <= 1'(0);
    end else begin
      PUSHED <= 5'(0);
      PURGED <= 5'(0);
      push_sel = 5'(0);
      purge_sel = 5'(0);
      if ((PURGE == 1'(1)) && (PURGE_BANK == 3'd0)) begin
        count[0] <= 4'd0;
        data[0][0] <= 16'(0);
        data[0][1] <= 16'(0);
        data[0][2] <= 16'(0);
        data[0][3] <= 16'(0);
        data[0][4] <= 16'(0);
        data[0][5] <= 16'(0);
        data[0][6] <= 16'(0);
        data[0][7] <= 16'(0);
        PURGED[0] <= 1'(1);
        purge_sel[0] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd0)) begin
          data[0][0] <= PUSH_DATA;
          count[0] <= 4'd1;
          PUSHED[0] <= 1'(1);
          push_sel[0] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd0)) begin
        data[0][7] <= data[0][6];
        data[0][6] <= data[0][5];
        data[0][5] <= data[0][4];
        data[0][4] <= data[0][3];
        data[0][3] <= data[0][2];
        data[0][2] <= data[0][1];
        data[0][1] <= data[0][0];
        data[0][0] <= PUSH_DATA;
        if (count[0] != 4'd8) begin
          count[0] <= count[0] + 1;
        end
        PUSHED[0] <= 1'(1);
        push_sel[0] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 3'd1)) begin
        count[1] <= 4'd0;
        data[1][0] <= 16'(0);
        data[1][1] <= 16'(0);
        data[1][2] <= 16'(0);
        data[1][3] <= 16'(0);
        data[1][4] <= 16'(0);
        data[1][5] <= 16'(0);
        data[1][6] <= 16'(0);
        data[1][7] <= 16'(0);
        PURGED[1] <= 1'(1);
        purge_sel[1] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd1)) begin
          data[1][0] <= PUSH_DATA;
          count[1] <= 4'd1;
          PUSHED[1] <= 1'(1);
          push_sel[1] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd1)) begin
        data[1][7] <= data[1][6];
        data[1][6] <= data[1][5];
        data[1][5] <= data[1][4];
        data[1][4] <= data[1][3];
        data[1][3] <= data[1][2];
        data[1][2] <= data[1][1];
        data[1][1] <= data[1][0];
        data[1][0] <= PUSH_DATA;
        if (count[1] != 4'd8) begin
          count[1] <= count[1] + 1;
        end
        PUSHED[1] <= 1'(1);
        push_sel[1] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 3'd2)) begin
        count[2] <= 4'd0;
        data[2][0] <= 16'(0);
        data[2][1] <= 16'(0);
        data[2][2] <= 16'(0);
        data[2][3] <= 16'(0);
        data[2][4] <= 16'(0);
        data[2][5] <= 16'(0);
        data[2][6] <= 16'(0);
        data[2][7] <= 16'(0);
        PURGED[2] <= 1'(1);
        purge_sel[2] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd2)) begin
          data[2][0] <= PUSH_DATA;
          count[2] <= 4'd1;
          PUSHED[2] <= 1'(1);
          push_sel[2] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd2)) begin
        data[2][7] <= data[2][6];
        data[2][6] <= data[2][5];
        data[2][5] <= data[2][4];
        data[2][4] <= data[2][3];
        data[2][3] <= data[2][2];
        data[2][2] <= data[2][1];
        data[2][1] <= data[2][0];
        data[2][0] <= PUSH_DATA;
        if (count[2] != 4'd8) begin
          count[2] <= count[2] + 1;
        end
        PUSHED[2] <= 1'(1);
        push_sel[2] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 3'd3)) begin
        count[3] <= 4'd0;
        data[3][0] <= 16'(0);
        data[3][1] <= 16'(0);
        data[3][2] <= 16'(0);
        data[3][3] <= 16'(0);
        data[3][4] <= 16'(0);
        data[3][5] <= 16'(0);
        data[3][6] <= 16'(0);
        data[3][7] <= 16'(0);
        PURGED[3] <= 1'(1);
        purge_sel[3] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd3)) begin
          data[3][0] <= PUSH_DATA;
          count[3] <= 4'd1;
          PUSHED[3] <= 1'(1);
          push_sel[3] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd3)) begin
        data[3][7] <= data[3][6];
        data[3][6] <= data[3][5];
        data[3][5] <= data[3][4];
        data[3][4] <= data[3][3];
        data[3][3] <= data[3][2];
        data[3][2] <= data[3][1];
        data[3][1] <= data[3][0];
        data[3][0] <= PUSH_DATA;
        if (count[3] != 4'd8) begin
          count[3] <= count[3] + 1;
        end
        PUSHED[3] <= 1'(1);
        push_sel[3] = 1'(1);
      end
      if ((PURGE == 1'(1)) && (PURGE_BANK == 3'd4)) begin
        count[4] <= 4'd0;
        data[4][0] <= 16'(0);
        data[4][1] <= 16'(0);
        data[4][2] <= 16'(0);
        data[4][3] <= 16'(0);
        data[4][4] <= 16'(0);
        data[4][5] <= 16'(0);
        data[4][6] <= 16'(0);
        data[4][7] <= 16'(0);
        PURGED[4] <= 1'(1);
        purge_sel[4] = 1'(1);
        if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd4)) begin
          data[4][0] <= PUSH_DATA;
          count[4] <= 4'd1;
          PUSHED[4] <= 1'(1);
          push_sel[4] = 1'(1);
        end
      end else if ((PUSH == 1'(1)) && (PUSH_BANK == 3'd4)) begin
        data[4][7] <= data[4][6];
        data[4][6] <= data[4][5];
        data[4][5] <= data[4][4];
        data[4][4] <= data[4][3];
        data[4][3] <= data[4][2];
        data[4][2] <= data[4][1];
        data[4][1] <= data[4][0];
        data[4][0] <= PUSH_DATA;
        if (count[4] != 4'd8) begin
          count[4] <= count[4] + 1;
        end
        PUSHED[4] <= 1'(1);
        push_sel[4] = 1'(1);
      end
      DROPPED <= 1'(((PUSH == 1'(1)) && (push_sel == 5'(0))) || ((PURGE == 1'(1)) && (purge_sel == 5'(0))));
      if ((PUSH == 1'(1)) && (push_sel != 5'(0)) && ((RD_VALID == 1'(0)) || (RD_READY == 1'(1)))) begin
        RD_DATA <= PUSH_DATA;
        RD_BANK <= PUSH_BANK;
        RD_VALID <= 1'(1);
      end else if (RD_READY == 1'(1)) begin
        RD_VALID <= 1'(0);
      end
    end
  end
endmodule
