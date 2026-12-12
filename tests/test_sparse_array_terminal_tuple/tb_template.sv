{% extends "lib/tb_base.sv" %}

{% block seq %}
    {% sv_line_anchor %}
    ##1;
    cb.rst <= '0;
    ##1;

    // Program every concrete member, including byte-lane-only writes.
    cpuif.write('h20, 32'hA0A1A2A3);
    cpuif.write('h40, 32'hB0B1B2B3);
    cpuif.write('h40, 32'h00000055, 4'b0001); // byte lane 0 only -> B0B1B255
    cpuif.write('h80, 32'hC0C1C2C3);
    cpuif.write('hA0, 32'h77000000, 4'b1000); // byte lane 3 only, reset value 0
    cpuif.write('hC0, 32'hD0D1D2D3);
    cpuif.write('h100, 32'hE0E1E2E3);

    // --- First row, first column: boundary member at the array start -------
    cpuif.assert_read('h20, 32'hA0A1A2A3);
    assert(dut.address_terminal.valid == 1'b1);
    assert(dut.address_terminal.is_gap == 1'b0);
    assert(dut.address_terminal.cls == 3'd1); // AT_CLASS_ARRAY_MEMBER
    assert(dut.address_terminal.offset == 9'h020);
    assert(dut.address_terminal.row == 1'd0);
    assert(dut.address_terminal.col == 2'd0);
    assert(dut.address_terminal.sw_readable == 1'b1);
    assert(dut.address_terminal.sw_writable == 1'b1);
    assert(dut.address_terminal.access_qualified == 1'b1);
    assert(dut.terminal_published_valid == 1'b1);
    assert(dut.terminal_published.cls == 3'd1);
    assert(dut.terminal_published.offset == 9'h020);
    assert(dut.terminal_published.row == 1'd0);
    assert(dut.terminal_published.col == 2'd0);
    assert(dut.terminal_published_data == 32'hA0A1A2A3);
    assert(dut.terminal_published_err == 1'b0);
    assert(dut.terminal_published_is_wr == 1'b0);

    // --- First row, middle column with a narrow-byte update ----------------
    cpuif.assert_read('h40, 32'hB0B1B255);
    assert(dut.address_terminal.row == 1'd0);
    assert(dut.address_terminal.col == 2'd1);
    assert(dut.terminal_published_data == 32'hB0B1B255);

    // --- First row, last column: legal member that genuinely holds zero ----
    cpuif.assert_read('h60, 32'h00000000);
    assert(dut.address_terminal.valid == 1'b1);
    assert(dut.address_terminal.cls == 3'd1);
    assert(dut.address_terminal.row == 1'd0);
    assert(dut.address_terminal.col == 2'd2);
    assert(dut.terminal_published.cls == 3'd1);
    assert(dut.terminal_published.row == 1'd0);
    assert(dut.terminal_published.col == 2'd2);
    assert(dut.terminal_published_data == 32'h00000000);
    assert(dut.terminal_published_err == 1'b0);

    // --- Second row members (real row index 1) ------------------------------
    cpuif.assert_read('h80, 32'hC0C1C2C3);
    assert(dut.address_terminal.row == 1'd1);
    assert(dut.address_terminal.col == 2'd0);
    assert(dut.terminal_published.row == 1'd1);
    assert(dut.terminal_published.col == 2'd0);

    cpuif.assert_read('hA0, 32'h77000000);
    assert(dut.address_terminal.row == 1'd1);
    assert(dut.address_terminal.col == 2'd1);

    cpuif.assert_read('hC0, 32'hD0D1D2D3);
    assert(dut.address_terminal.row == 1'd1);
    assert(dut.address_terminal.col == 2'd2);

    // --- Last valid array member -> independent register keeps its meaning -
    cpuif.assert_read('h100, 32'hE0E1E2E3);
    assert(dut.address_terminal.valid == 1'b1);
    assert(dut.address_terminal.cls == 3'd2); // AT_CLASS_STANDALONE
    assert(dut.terminal_published.cls == 3'd2);
    assert(dut.terminal_published.offset == 9'h100);
    assert(dut.terminal_published_data == 32'hE0E1E2E3);

    // --- Unallocated intervals: each has its own class and a real error ----
    cpuif.assert_read('h24, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.is_gap == 1'b1);
    assert(dut.address_terminal.valid == 1'b0);
    assert(dut.address_terminal.cls == 3'd3); // AT_CLASS_ARRAY_GAP
    assert(dut.terminal_published.cls == 3'd3);
    assert(dut.terminal_published_err == 1'b1);

    cpuif.assert_read('h44, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.cls == 3'd3); // inter-column slot

    cpuif.assert_read('h64, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.is_gap == 1'b1);
    assert(dut.address_terminal.cls == 3'd4); // AT_CLASS_ROW_GAP

    cpuif.assert_read('h84, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.cls == 3'd3);

    cpuif.assert_read('hA4, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.cls == 3'd3);

    cpuif.assert_read('hC4, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.cls == 3'd5); // AT_CLASS_OBJECT_GAP

    cpuif.assert_read('h104, 32'h00000000, 32'hFFFFFFFF, 1'b1);
    assert(dut.address_terminal.cls == 3'd6); // AT_CLASS_OUTSIDE

    // A narrow/full write to a gap is an error and must never become a write
    // confirmation for a neighboring or same-valued member.
    cpuif.write('h24, 32'h12345678, 4'hF, 1'b1);
    assert(dut.terminal_published_is_wr == 1'b1);
    assert(dut.terminal_published.cls == 3'd3);
    assert(dut.terminal_published_err == 1'b1);

    // All real members retain exactly the bytes selected by their own writes.
    cpuif.assert_read('h20, 32'hA0A1A2A3);
    cpuif.assert_read('h40, 32'hB0B1B255);
    cpuif.assert_read('h60, 32'h00000000);
    cpuif.assert_read('h80, 32'hC0C1C2C3);
    cpuif.assert_read('hA0, 32'h77000000);
    cpuif.assert_read('hC0, 32'hD0D1D2D3);
    cpuif.assert_read('h100, 32'hE0E1E2E3);
{% endblock %}
