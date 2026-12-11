{% extends "lib/tb_base.sv" %}

{% block seq %}
    {% sv_line_anchor %}
    ##1;
    cb.rst <= '0;
    ##1;

    //----------------------------------------------------------------------
    // Reset values read back across the four 16-bit sub-words of wide_rw
    //----------------------------------------------------------------------
    cpuif.assert_read('h00, 'hCDEF);
    cpuif.assert_read('h02, 'h89AB);
    cpuif.assert_read('h04, 'h4567);
    cpuif.assert_read('h06, 'h0123);
    cpuif.assert_read('h08, 'hBEEF);

    //----------------------------------------------------------------------
    // Full-width write: all four sub-words, in ascending order
    //----------------------------------------------------------------------
    cpuif.write('h00, 'h1111);
    cpuif.write('h02, 'h2222);
    cpuif.write('h04, 'h3333);
    cpuif.write('h06, 'h4444);
    @cb;
    assert(cb.hwif_out.wide_rw.whole.value == 64'h4444_3333_2222_1111)
        else $error("full four-subword write mismatch: %h", cb.hwif_out.wide_rw.whole.value);
    cpuif.assert_read('h00, 'h1111);
    cpuif.assert_read('h02, 'h2222);
    cpuif.assert_read('h04, 'h3333);
    cpuif.assert_read('h06, 'h4444);

    //----------------------------------------------------------------------
    // Local (single sub-word) write preserves the other three sub-words
    //----------------------------------------------------------------------
    cpuif.write('h02, 'hAAAA);
    @cb;
    assert(cb.hwif_out.wide_rw.whole.value == 64'h4444_3333_AAAA_1111)
        else $error("single-subword partial write corrupted neighbors: %h",
                    cb.hwif_out.wide_rw.whole.value);
    cpuif.assert_read('h00, 'h1111);
    cpuif.assert_read('h02, 'hAAAA);
    cpuif.assert_read('h04, 'h3333);
    cpuif.assert_read('h06, 'h4444);

    //----------------------------------------------------------------------
    // Byte strobes merge within a single sub-word (PSTRB is 1 bit per byte)
    // Current sub-word @0x04 is 0x3333.
    //----------------------------------------------------------------------
    cpuif.write('h04, 'h00BB, 2'b01);
    @cb;
    cpuif.assert_read('h04, 'h33BB);
    cpuif.write('h04, 'hCC00, 2'b10);
    @cb;
    cpuif.assert_read('h04, 'hCCBB);
    assert(cb.hwif_out.wide_rw.whole.value[47:32] == 16'hCCBB)
        else $error("byte-strobe merge mismatch: %h", cb.hwif_out.wide_rw.whole.value[47:32]);

    //----------------------------------------------------------------------
    // Out-of-order sub-words and a skipped middle sub-word: each committed
    // slice is independently readable; the skipped slice keeps its prior
    // legal content (0xAAAA @0x02).
    //----------------------------------------------------------------------
    cpuif.write('h00, 'h7777);
    cpuif.write('h06, 'h9999);
    cpuif.write('h04, 'h4000);
    @cb;
    cpuif.assert_read('h00, 'h7777);
    cpuif.assert_read('h02, 'hAAAA);
    cpuif.assert_read('h04, 'h4000);
    cpuif.assert_read('h06, 'h9999);

    //----------------------------------------------------------------------
    // Immediately adjacent narrow register at 0x08 stays independent.
    // Crossing the last wide sub-word (0x06) lands on after_reg (0x08).
    //----------------------------------------------------------------------
    cpuif.write('h08, 'h1234);
    @cb;
    assert(cb.hwif_out.after_reg.narrow.value == 16'h1234)
        else $error("adjacent narrow register write failed: %h", cb.hwif_out.after_reg.narrow.value);
    cpuif.assert_read('h08, 'h1234);
    cpuif.assert_read('h06, 'h9999);
    cpuif.write('h06, 'hDEAD);
    @cb;
    cpuif.assert_read('h08, 'h1234);
    cpuif.assert_read('h06, 'hDEAD);
    assert(cb.hwif_out.after_reg.narrow.value == 16'h1234)
        else $error("wide boundary access disturbed adjacent narrow register");

    //----------------------------------------------------------------------
    // Field spanning only the middle two sub-words of wide_mid @0x10
    //----------------------------------------------------------------------
    cpuif.assert_read('h10, 'h0000); // sub-word 0 is outside the field
    cpuif.assert_read('h12, 'h3344);
    cpuif.assert_read('h14, 'h1122);
    cpuif.assert_read('h16, 'h0000); // sub-word 3 is outside the field
    cpuif.write('h12, 'h5566);
    @cb;
    cpuif.assert_read('h12, 'h5566);
    cpuif.assert_read('h14, 'h1122); // neighboring field sub-word retained
    cpuif.write('h14, 'h7788);
    @cb;
    cpuif.assert_read('h12, 'h5566);
    cpuif.assert_read('h14, 'h7788);

    //----------------------------------------------------------------------
    // msb0-declared spanning field wide_msb0.m[12:34]
    //----------------------------------------------------------------------
    cpuif.write('h20, 'hA000);
    cpuif.write('h22, 'hBEEF);
    cpuif.write('h24, 'h0005);
    @cb;
    cpuif.assert_read('h20, 'hA000);
    cpuif.assert_read('h22, 'hBEEF);
    cpuif.assert_read('h24, 'h0005);
    // A single sub-word update leaves the others intact
    cpuif.write('h20, 'h3000);
    @cb;
    cpuif.assert_read('h20, 'h3000);
    cpuif.assert_read('h22, 'hBEEF);
    cpuif.assert_read('h24, 'h0005);

    //----------------------------------------------------------------------
    // Spanning on-write (write-1-clear) field: each sub-word window only
    // clears its own slice.
    //----------------------------------------------------------------------
    cpuif.write('h30, 'h00FF);
    @cb;
    assert(cb.hwif_out.wide_woclr.clr.value == 64'hFFFF_FFFF_FFFF_FF00)
        else $error("woclr sub-word 0 mismatch: %h", cb.hwif_out.wide_woclr.clr.value);
    cpuif.write('h36, 'h0F0F);
    @cb;
    assert(cb.hwif_out.wide_woclr.clr.value == 64'hF0F0_FFFF_FFFF_FF00)
        else $error("woclr sub-word 3 mismatch: %h", cb.hwif_out.wide_woclr.clr.value);

    //----------------------------------------------------------------------
    // Write double-buffered wide register: partial group is not visible
    // until the highest-address sub-word (0x46) completes the group.
    //----------------------------------------------------------------------
    cpuif.assert_read('h40, 'h0000);
    cpuif.write('h40, 'h1111);
    cpuif.write('h42, 'h2222);
    cpuif.write('h44, 'h3333);
    @cb;
    assert(cb.hwif_out.wide_buf.atom.value == 64'h0000_0000_0000_0000)
        else $error("buffered group published before all sub-words arrived: %h",
                    cb.hwif_out.wide_buf.atom.value);
    cpuif.assert_read('h40, 'h0000);
    cpuif.assert_read('h42, 'h0000);
    cpuif.assert_read('h44, 'h0000);
    cpuif.write('h46, 'h4444);
    repeat(3) @cb;
    assert(cb.hwif_out.wide_buf.atom.value == 64'h4444_3333_2222_1111)
        else $error("buffered group commit mismatch: %h", cb.hwif_out.wide_buf.atom.value);
    cpuif.assert_read('h40, 'h1111);
    cpuif.assert_read('h42, 'h2222);
    cpuif.assert_read('h44, 'h3333);
    cpuif.assert_read('h46, 'h4444);

{% endblock %}
