-- PyXHDL support functions.

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
use ieee.float_pkg.all;

package pyxhdl is
  type uint_array1d is array(natural range <>) of unsigned;
  type uint_array2d is array(natural range <>) of uint_array1d;
  type uint_array3d is array(natural range <>) of uint_array2d;
  type uint_array4d is array(natural range <>) of uint_array3d;

  type sint_array1d is array(natural range <>) of signed;
  type sint_array2d is array(natural range <>) of sint_array1d;
  type sint_array3d is array(natural range <>) of sint_array2d;
  type sint_array4d is array(natural range <>) of sint_array3d;

  type bits_array1d is array(natural range <>) of std_logic_vector;
  type bits_array2d is array(natural range <>) of bits_array1d;
  type bits_array3d is array(natural range <>) of bits_array2d;
  type bits_array4d is array(natural range <>) of bits_array3d;

  type slv_array1d is array(natural range <>) of std_logic;
  type slv_array2d is array(natural range <>) of slv_array1d;
  type slv_array3d is array(natural range <>) of slv_array2d;
  type slv_array4d is array(natural range <>) of slv_array3d;

  type float_array1d is array(natural range <>) of float;
  type float_array2d is array(natural range <>) of float_array1d;
  type float_array3d is array(natural range <>) of float_array2d;
  type float_array4d is array(natural range <>) of float_array3d;

  type bool_array1d is array(natural range <>) of boolean;
  type bool_array2d is array(natural range <>) of bool_array1d;
  type bool_array3d is array(natural range <>) of bool_array2d;
  type bool_array4d is array(natural range <>) of bool_array3d;

  type integer_array1d is array(natural range <>) of integer;
  type integer_array2d is array(natural range <>) of integer_array1d;
  type integer_array3d is array(natural range <>) of integer_array2d;
  type integer_array4d is array(natural range <>) of integer_array3d;

  type real_array1d is array(natural range <>) of real;
  type real_array2d is array(natural range <>) of real_array1d;
  type real_array3d is array(natural range <>) of real_array2d;
  type real_array4d is array(natural range <>) of real_array3d;

  function sint_ifexp(test : in boolean; texp : in signed; fexp : in signed) return signed;
  function uint_ifexp(test : in boolean; texp : in unsigned; fexp : in unsigned) return unsigned;
  function bool_ifexp(test : in boolean; texp : in boolean; fexp : in boolean) return boolean;
  function float_ifexp(test : in boolean; texp : in float; fexp : in float) return float;
  function bits_ifexp(test : in boolean; texp : in std_logic_vector; fexp : in std_logic_vector) return std_logic_vector;
  function bits_ifexp(test : in boolean; texp : in std_logic; fexp : in std_logic) return std_logic;
  function real_ifexp(test : in boolean; texp : in real; fexp : in real) return real;
  function integer_ifexp(test : in boolean; texp : in integer; fexp : in integer) return integer;

  function bits_resize(value : in std_logic; nbits : in natural) return std_logic_vector;
  function bits_resize(value : in std_logic_vector; nbits : in natural) return std_logic_vector;
  function bits_select(value : in std_logic_vector; n : in natural) return std_logic;

  function cvt_unsigned(value : in std_logic; nbits : in natural) return unsigned;
  function cvt_signed(value : in std_logic; nbits : in natural) return signed;

  function cvt_unsigned(value : in std_logic_vector; nbits : in natural) return unsigned;
  function cvt_signed(value : in std_logic_vector; nbits : in natural) return signed;

  function cvt_bits(value : in unsigned) return std_logic_vector;

  function bit_shl(value : in unsigned; nbits : in natural) return unsigned;
  function bit_shr(value : in unsigned; nbits : in natural) return unsigned;

  function bit_shl(value : in std_logic_vector; nbits : in natural) return std_logic_vector;
  function bit_shr(value : in std_logic_vector; nbits : in natural) return std_logic_vector;

  function float_equal(value : in float; ref_value : in real; eps: in real) return boolean;
  function float_equal(value : in real; ref_value : in real; eps: in real) return boolean;
end package;

package body pyxhdl is
  function sint_ifexp(test : in boolean; texp : in signed; fexp : in signed) return signed is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function uint_ifexp(test : in boolean; texp : in unsigned; fexp : in unsigned) return unsigned is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function bool_ifexp(test : in boolean; texp : in boolean; fexp : in boolean) return boolean is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function float_ifexp(test : in boolean; texp : in float; fexp : in float) return float is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function bits_ifexp(test : in boolean; texp : in std_logic_vector; fexp : in std_logic_vector) return std_logic_vector is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function bits_ifexp(test : in boolean; texp : in std_logic; fexp : in std_logic) return std_logic is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function real_ifexp(test : in boolean; texp : in real; fexp : in real) return real is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function integer_ifexp(test : in boolean; texp : in integer; fexp : in integer) return integer is
  begin
    if test then
      return texp;
    else
      return fexp;
    end if;
  end function;

  function bits_resize(value : in std_logic; nbits : in natural) return std_logic_vector is
    variable res : std_logic_vector(nbits - 1 downto 0) := (others => '0');
  begin
    res(0) := value;
    return res;
  end function;

  function bits_resize(value : in std_logic_vector; nbits : in natural) return std_logic_vector is
    variable res : std_logic_vector(nbits - 1 downto 0) := (others => '0');
  begin
    if nbits >= value'length then
      res(value'length - 1 downto 0) := value;
    else
      res := value(nbits - 1 downto 0);
    end if;
    return res;
  end function;

  function bits_select(value : in std_logic_vector; n : in natural) return std_logic is
  begin
    return value(n);
  end function;

  function cvt_unsigned(value : in std_logic; nbits : in natural) return unsigned is
  begin
    return unsigned(bits_resize(value, nbits));
  end function;

  function cvt_signed(value : in std_logic; nbits : in natural) return signed is
  begin
    return signed(bits_resize(value, nbits));
  end function;

  function cvt_unsigned(value : in std_logic_vector; nbits : in natural) return unsigned is
  begin
    return unsigned(bits_resize(value, nbits));
  end function;

  function cvt_signed(value : in std_logic_vector; nbits : in natural) return signed is
  begin
    return signed(bits_resize(value, nbits));
  end function;

  function cvt_bits(value : in unsigned) return std_logic_vector is
  begin
    -- This API exists because std_logic_vector(value)(0) is illegal, while
    -- cvt_bits(value)(0) is. Go figure.
    return std_logic_vector(value);
  end function;

  function bit_shl(value : in unsigned; nbits : in natural) return unsigned is
  begin
    return shift_left(value, nbits);
  end function;

  function bit_shr(value : in unsigned; nbits : in natural) return unsigned is
  begin
    return shift_right(value, nbits);
  end function;

  function bit_shl(value : in std_logic_vector; nbits : in natural) return std_logic_vector is
  begin
    return std_logic_vector(shift_left(unsigned(value), nbits));
  end function;

  function bit_shr(value : in std_logic_vector; nbits : in natural) return std_logic_vector is
  begin
    return std_logic_vector(shift_right(unsigned(value), nbits));
  end function;

  function float_equal(value : in float; ref_value : in real; eps: in real) return boolean is
    variable xvalue : real := to_real(value);
    variable toll : real := realmax(abs(xvalue), abs(ref_value)) * eps;
  begin
    return abs(xvalue - ref_value) <= toll;
  end function;

  function float_equal(value : in real; ref_value : in real; eps: in real) return boolean is
    variable toll : real := realmax(abs(value), abs(ref_value)) * eps;
  begin
    return abs(value - ref_value) <= toll;
  end function;
end package body;


library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
use ieee.float_pkg.all;
use std.textio.all;

library work;
use work.all;

-- Entity "SampleBanks5" is "SampleBanks5" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
entity SampleBanks5 is
  port (
    CLK : in std_logic;
    RST_N : in std_logic;
    PUSH : in std_logic;
    PUSH_BANK : in unsigned(2 downto 0);
    PUSH_DATA : in std_logic_vector(15 downto 0);
    PURGE : in std_logic;
    PURGE_BANK : in unsigned(2 downto 0);
    RD_READY : in std_logic;
    RD_DATA : out std_logic_vector(15 downto 0);
    RD_BANK : out unsigned(2 downto 0);
    RD_VALID : out std_logic;
    BANK_HEAD : out pyxhdl.bits_array1d(0 to 4)(15 downto 0);
    BANK_DATA : out pyxhdl.bits_array2d(0 to 4)(0 to 7)(15 downto 0);
    BANK_COUNT : out pyxhdl.uint_array1d(0 to 4)(3 downto 0);
    BANK_VALID : out std_logic_vector(4 downto 0);
    BANK_FULL : out std_logic_vector(4 downto 0);
    PUSHED : out std_logic_vector(4 downto 0);
    PURGED : out std_logic_vector(4 downto 0);
    DROPPED : out std_logic
  );
end entity;
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
use ieee.float_pkg.all;
use std.textio.all;

library work;
use work.all;

-- Entity "SampleBanks" is "SampleBanks" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
entity SampleBanks is
  port (
    CLK : in std_logic;
    RST_N : in std_logic;
    PUSH : in std_logic;
    PUSH_BANK : in unsigned(2 downto 0);
    PUSH_DATA : in std_logic_vector(15 downto 0);
    PURGE : in std_logic;
    PURGE_BANK : in unsigned(2 downto 0);
    RD_READY : in std_logic;
    RD_DATA : out std_logic_vector(15 downto 0);
    RD_BANK : out unsigned(2 downto 0);
    RD_VALID : out std_logic;
    BANK_HEAD : out pyxhdl.bits_array1d(0 to 4)(15 downto 0);
    BANK_DATA : out pyxhdl.bits_array2d(0 to 4)(0 to 7)(15 downto 0);
    BANK_COUNT : out pyxhdl.uint_array1d(0 to 4)(3 downto 0);
    BANK_VALID : out std_logic_vector(4 downto 0);
    BANK_FULL : out std_logic_vector(4 downto 0);
    PUSHED : out std_logic_vector(4 downto 0);
    PURGED : out std_logic_vector(4 downto 0);
    DROPPED : out std_logic
  );
end entity;
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
use ieee.float_pkg.all;
use std.textio.all;

library work;
use work.all;

-- Entity "SampleBanks5" is "SampleBanks5" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
architecture behavior of SampleBanks5 is
begin
  SampleBanks_1 : entity SampleBanks
  port map (
    CLK => CLK,
    RST_N => RST_N,
    PUSH => PUSH,
    PUSH_BANK => PUSH_BANK,
    PUSH_DATA => PUSH_DATA,
    PURGE => PURGE,
    PURGE_BANK => PURGE_BANK,
    RD_READY => RD_READY,
    RD_DATA => RD_DATA,
    RD_BANK => RD_BANK,
    RD_VALID => RD_VALID,
    BANK_HEAD => BANK_HEAD,
    BANK_DATA => BANK_DATA,
    BANK_COUNT => BANK_COUNT,
    BANK_VALID => BANK_VALID,
    BANK_FULL => BANK_FULL,
    PUSHED => PUSHED,
    PURGED => PURGED,
    DROPPED => DROPPED
  );
end architecture;
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;
use ieee.math_real.all;
use ieee.float_pkg.all;
use std.textio.all;

library work;
use work.all;

-- Entity "SampleBanks" is "SampleBanks" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(3)', 'PUSH_DATA': 'bits(16)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(3)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(16)', 'RD_BANK': 'uint(3)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(5, 16)', 'BANK_DATA': 'bits(5, 8, 16)', 'BANK_COUNT': 'uint(5, 4)', 'BANK_VALID': 'bits(5)', 'BANK_FULL': 'bits(5)', 'PUSHED': 'bits(5)', 'PURGED': 'bits(5)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
architecture behavior of SampleBanks is
  signal data : pyxhdl.bits_array2d(0 to 4)(0 to 7)(15 downto 0);
  signal count : pyxhdl.uint_array1d(0 to 4)(3 downto 0);
begin
  BANK_HEAD(0) <= data(0)(0);
  BANK_DATA(0)(0) <= data(0)(0);
  BANK_DATA(0)(1) <= data(0)(1);
  BANK_DATA(0)(2) <= data(0)(2);
  BANK_DATA(0)(3) <= data(0)(3);
  BANK_DATA(0)(4) <= data(0)(4);
  BANK_DATA(0)(5) <= data(0)(5);
  BANK_DATA(0)(6) <= data(0)(6);
  BANK_DATA(0)(7) <= data(0)(7);
  BANK_COUNT(0) <= count(0);
  BANK_VALID(0) <= pyxhdl.bits_ifexp(count(0) /= to_unsigned(0, 4), '1', '0');
  BANK_FULL(0) <= pyxhdl.bits_ifexp(count(0) = to_unsigned(8, 4), '1', '0');
  BANK_HEAD(1) <= data(1)(0);
  BANK_DATA(1)(0) <= data(1)(0);
  BANK_DATA(1)(1) <= data(1)(1);
  BANK_DATA(1)(2) <= data(1)(2);
  BANK_DATA(1)(3) <= data(1)(3);
  BANK_DATA(1)(4) <= data(1)(4);
  BANK_DATA(1)(5) <= data(1)(5);
  BANK_DATA(1)(6) <= data(1)(6);
  BANK_DATA(1)(7) <= data(1)(7);
  BANK_COUNT(1) <= count(1);
  BANK_VALID(1) <= pyxhdl.bits_ifexp(count(1) /= to_unsigned(0, 4), '1', '0');
  BANK_FULL(1) <= pyxhdl.bits_ifexp(count(1) = to_unsigned(8, 4), '1', '0');
  BANK_HEAD(2) <= data(2)(0);
  BANK_DATA(2)(0) <= data(2)(0);
  BANK_DATA(2)(1) <= data(2)(1);
  BANK_DATA(2)(2) <= data(2)(2);
  BANK_DATA(2)(3) <= data(2)(3);
  BANK_DATA(2)(4) <= data(2)(4);
  BANK_DATA(2)(5) <= data(2)(5);
  BANK_DATA(2)(6) <= data(2)(6);
  BANK_DATA(2)(7) <= data(2)(7);
  BANK_COUNT(2) <= count(2);
  BANK_VALID(2) <= pyxhdl.bits_ifexp(count(2) /= to_unsigned(0, 4), '1', '0');
  BANK_FULL(2) <= pyxhdl.bits_ifexp(count(2) = to_unsigned(8, 4), '1', '0');
  BANK_HEAD(3) <= data(3)(0);
  BANK_DATA(3)(0) <= data(3)(0);
  BANK_DATA(3)(1) <= data(3)(1);
  BANK_DATA(3)(2) <= data(3)(2);
  BANK_DATA(3)(3) <= data(3)(3);
  BANK_DATA(3)(4) <= data(3)(4);
  BANK_DATA(3)(5) <= data(3)(5);
  BANK_DATA(3)(6) <= data(3)(6);
  BANK_DATA(3)(7) <= data(3)(7);
  BANK_COUNT(3) <= count(3);
  BANK_VALID(3) <= pyxhdl.bits_ifexp(count(3) /= to_unsigned(0, 4), '1', '0');
  BANK_FULL(3) <= pyxhdl.bits_ifexp(count(3) = to_unsigned(8, 4), '1', '0');
  BANK_HEAD(4) <= data(4)(0);
  BANK_DATA(4)(0) <= data(4)(0);
  BANK_DATA(4)(1) <= data(4)(1);
  BANK_DATA(4)(2) <= data(4)(2);
  BANK_DATA(4)(3) <= data(4)(3);
  BANK_DATA(4)(4) <= data(4)(4);
  BANK_DATA(4)(5) <= data(4)(5);
  BANK_DATA(4)(6) <= data(4)(6);
  BANK_DATA(4)(7) <= data(4)(7);
  BANK_COUNT(4) <= count(4);
  BANK_VALID(4) <= pyxhdl.bits_ifexp(count(4) /= to_unsigned(0, 4), '1', '0');
  BANK_FULL(4) <= pyxhdl.bits_ifexp(count(4) = to_unsigned(8, 4), '1', '0');
  update : process (CLK)
    variable push_sel : std_logic_vector(4 downto 0);
    variable purge_sel : std_logic_vector(4 downto 0);
  begin
    if rising_edge(CLK) then
      if RST_N /= '1' then
        count(0) <= to_unsigned(0, 4);
        data(0)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(0)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        count(1) <= to_unsigned(0, 4);
        data(1)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(1)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        count(2) <= to_unsigned(0, 4);
        data(2)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(2)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        count(3) <= to_unsigned(0, 4);
        data(3)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(3)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        count(4) <= to_unsigned(0, 4);
        data(4)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        data(4)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        push_sel := pyxhdl.cvt_bits(to_unsigned(0, 5));
        purge_sel := pyxhdl.cvt_bits(to_unsigned(0, 5));
        PUSHED <= pyxhdl.cvt_bits(to_unsigned(0, 5));
        PURGED <= pyxhdl.cvt_bits(to_unsigned(0, 5));
        DROPPED <= '0';
        RD_DATA <= pyxhdl.cvt_bits(to_unsigned(0, 16));
        RD_BANK <= to_unsigned(0, 3);
        RD_VALID <= '0';
      else
        PUSHED <= pyxhdl.cvt_bits(to_unsigned(0, 5));
        PURGED <= pyxhdl.cvt_bits(to_unsigned(0, 5));
        push_sel := pyxhdl.cvt_bits(to_unsigned(0, 5));
        purge_sel := pyxhdl.cvt_bits(to_unsigned(0, 5));
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(0, 3)) then
          count(0) <= to_unsigned(0, 4);
          data(0)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(0)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          PURGED(0) <= '1';
          purge_sel(0) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(0, 3)) then
            data(0)(0) <= PUSH_DATA;
            count(0) <= to_unsigned(1, 4);
            PUSHED(0) <= '1';
            push_sel(0) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(0, 3)) then
          data(0)(7) <= data(0)(6);
          data(0)(6) <= data(0)(5);
          data(0)(5) <= data(0)(4);
          data(0)(4) <= data(0)(3);
          data(0)(3) <= data(0)(2);
          data(0)(2) <= data(0)(1);
          data(0)(1) <= data(0)(0);
          data(0)(0) <= PUSH_DATA;
          if count(0) /= to_unsigned(8, 4) then
            count(0) <= count(0) + 1;
          end if;
          PUSHED(0) <= '1';
          push_sel(0) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(1, 3)) then
          count(1) <= to_unsigned(0, 4);
          data(1)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(1)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          PURGED(1) <= '1';
          purge_sel(1) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(1, 3)) then
            data(1)(0) <= PUSH_DATA;
            count(1) <= to_unsigned(1, 4);
            PUSHED(1) <= '1';
            push_sel(1) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(1, 3)) then
          data(1)(7) <= data(1)(6);
          data(1)(6) <= data(1)(5);
          data(1)(5) <= data(1)(4);
          data(1)(4) <= data(1)(3);
          data(1)(3) <= data(1)(2);
          data(1)(2) <= data(1)(1);
          data(1)(1) <= data(1)(0);
          data(1)(0) <= PUSH_DATA;
          if count(1) /= to_unsigned(8, 4) then
            count(1) <= count(1) + 1;
          end if;
          PUSHED(1) <= '1';
          push_sel(1) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(2, 3)) then
          count(2) <= to_unsigned(0, 4);
          data(2)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(2)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          PURGED(2) <= '1';
          purge_sel(2) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(2, 3)) then
            data(2)(0) <= PUSH_DATA;
            count(2) <= to_unsigned(1, 4);
            PUSHED(2) <= '1';
            push_sel(2) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(2, 3)) then
          data(2)(7) <= data(2)(6);
          data(2)(6) <= data(2)(5);
          data(2)(5) <= data(2)(4);
          data(2)(4) <= data(2)(3);
          data(2)(3) <= data(2)(2);
          data(2)(2) <= data(2)(1);
          data(2)(1) <= data(2)(0);
          data(2)(0) <= PUSH_DATA;
          if count(2) /= to_unsigned(8, 4) then
            count(2) <= count(2) + 1;
          end if;
          PUSHED(2) <= '1';
          push_sel(2) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(3, 3)) then
          count(3) <= to_unsigned(0, 4);
          data(3)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(3)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          PURGED(3) <= '1';
          purge_sel(3) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(3, 3)) then
            data(3)(0) <= PUSH_DATA;
            count(3) <= to_unsigned(1, 4);
            PUSHED(3) <= '1';
            push_sel(3) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(3, 3)) then
          data(3)(7) <= data(3)(6);
          data(3)(6) <= data(3)(5);
          data(3)(5) <= data(3)(4);
          data(3)(4) <= data(3)(3);
          data(3)(3) <= data(3)(2);
          data(3)(2) <= data(3)(1);
          data(3)(1) <= data(3)(0);
          data(3)(0) <= PUSH_DATA;
          if count(3) /= to_unsigned(8, 4) then
            count(3) <= count(3) + 1;
          end if;
          PUSHED(3) <= '1';
          push_sel(3) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(4, 3)) then
          count(4) <= to_unsigned(0, 4);
          data(4)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(4) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(5) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(6) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          data(4)(7) <= pyxhdl.cvt_bits(to_unsigned(0, 16));
          PURGED(4) <= '1';
          purge_sel(4) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(4, 3)) then
            data(4)(0) <= PUSH_DATA;
            count(4) <= to_unsigned(1, 4);
            PUSHED(4) <= '1';
            push_sel(4) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(4, 3)) then
          data(4)(7) <= data(4)(6);
          data(4)(6) <= data(4)(5);
          data(4)(5) <= data(4)(4);
          data(4)(4) <= data(4)(3);
          data(4)(3) <= data(4)(2);
          data(4)(2) <= data(4)(1);
          data(4)(1) <= data(4)(0);
          data(4)(0) <= PUSH_DATA;
          if count(4) /= to_unsigned(8, 4) then
            count(4) <= count(4) + 1;
          end if;
          PUSHED(4) <= '1';
          push_sel(4) := '1';
        end if;
        DROPPED <= pyxhdl.bits_ifexp(((PUSH = '1') and (push_sel = pyxhdl.cvt_bits(to_unsigned(0, 5)))) or ((PURGE = '1') and (purge_sel = pyxhdl.cvt_bits(to_unsigned(0, 5)))), '1', '0');
        if (PUSH = '1') and (push_sel /= pyxhdl.cvt_bits(to_unsigned(0, 5))) and ((RD_VALID = '0') or (RD_READY = '1')) then
          RD_DATA <= PUSH_DATA;
          RD_BANK <= PUSH_BANK;
          RD_VALID <= '1';
        elsif RD_READY = '1' then
          RD_VALID <= '0';
        end if;
      end if;
    end if;
  end process;
end architecture;
