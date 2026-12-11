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

-- Entity "SampleBanks3" is "SampleBanks3" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
entity SampleBanks3 is
  port (
    CLK : in std_logic;
    RST_N : in std_logic;
    PUSH : in std_logic;
    PUSH_BANK : in unsigned(1 downto 0);
    PUSH_DATA : in std_logic_vector(7 downto 0);
    PURGE : in std_logic;
    PURGE_BANK : in unsigned(1 downto 0);
    RD_READY : in std_logic;
    RD_DATA : out std_logic_vector(7 downto 0);
    RD_BANK : out unsigned(1 downto 0);
    RD_VALID : out std_logic;
    BANK_HEAD : out pyxhdl.bits_array1d(0 to 2)(7 downto 0);
    BANK_DATA : out pyxhdl.bits_array2d(0 to 2)(0 to 3)(7 downto 0);
    BANK_COUNT : out pyxhdl.uint_array1d(0 to 2)(2 downto 0);
    BANK_VALID : out std_logic_vector(2 downto 0);
    BANK_FULL : out std_logic_vector(2 downto 0);
    PUSHED : out std_logic_vector(2 downto 0);
    PURGED : out std_logic_vector(2 downto 0);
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
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
entity SampleBanks is
  port (
    CLK : in std_logic;
    RST_N : in std_logic;
    PUSH : in std_logic;
    PUSH_BANK : in unsigned(1 downto 0);
    PUSH_DATA : in std_logic_vector(7 downto 0);
    PURGE : in std_logic;
    PURGE_BANK : in unsigned(1 downto 0);
    RD_READY : in std_logic;
    RD_DATA : out std_logic_vector(7 downto 0);
    RD_BANK : out unsigned(1 downto 0);
    RD_VALID : out std_logic;
    BANK_HEAD : out pyxhdl.bits_array1d(0 to 2)(7 downto 0);
    BANK_DATA : out pyxhdl.bits_array2d(0 to 2)(0 to 3)(7 downto 0);
    BANK_COUNT : out pyxhdl.uint_array1d(0 to 2)(2 downto 0);
    BANK_VALID : out std_logic_vector(2 downto 0);
    BANK_FULL : out std_logic_vector(2 downto 0);
    PUSHED : out std_logic_vector(2 downto 0);
    PURGED : out std_logic_vector(2 downto 0);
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

-- Entity "SampleBanks3" is "SampleBanks3" with:
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
architecture behavior of SampleBanks3 is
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
-- 	args={'CLK': 'bits(1)', 'RST_N': 'bits(1)', 'PUSH': 'bits(1)', 'PUSH_BANK': 'uint(2)', 'PUSH_DATA': 'bits(8)', 'PURGE': 'bits(1)', 'PURGE_BANK': 'uint(2)', 'RD_READY': 'bits(1)', 'RD_DATA': 'bits(8)', 'RD_BANK': 'uint(2)', 'RD_VALID': 'bits(1)', 'BANK_HEAD': 'bits(3, 8)', 'BANK_DATA': 'bits(3, 4, 8)', 'BANK_COUNT': 'uint(3, 3)', 'BANK_VALID': 'bits(3)', 'BANK_FULL': 'bits(3)', 'PUSHED': 'bits(3)', 'PURGED': 'bits(3)', 'DROPPED': 'bits(1)'}
-- 	kwargs={}
architecture behavior of SampleBanks is
  signal data : pyxhdl.bits_array2d(0 to 2)(0 to 3)(7 downto 0);
  signal count : pyxhdl.uint_array1d(0 to 2)(2 downto 0);
begin
  BANK_HEAD(0) <= data(0)(0);
  BANK_DATA(0)(0) <= data(0)(0);
  BANK_DATA(0)(1) <= data(0)(1);
  BANK_DATA(0)(2) <= data(0)(2);
  BANK_DATA(0)(3) <= data(0)(3);
  BANK_COUNT(0) <= count(0);
  BANK_VALID(0) <= pyxhdl.bits_ifexp(count(0) /= to_unsigned(0, 3), '1', '0');
  BANK_FULL(0) <= pyxhdl.bits_ifexp(count(0) = to_unsigned(4, 3), '1', '0');
  BANK_HEAD(1) <= data(1)(0);
  BANK_DATA(1)(0) <= data(1)(0);
  BANK_DATA(1)(1) <= data(1)(1);
  BANK_DATA(1)(2) <= data(1)(2);
  BANK_DATA(1)(3) <= data(1)(3);
  BANK_COUNT(1) <= count(1);
  BANK_VALID(1) <= pyxhdl.bits_ifexp(count(1) /= to_unsigned(0, 3), '1', '0');
  BANK_FULL(1) <= pyxhdl.bits_ifexp(count(1) = to_unsigned(4, 3), '1', '0');
  BANK_HEAD(2) <= data(2)(0);
  BANK_DATA(2)(0) <= data(2)(0);
  BANK_DATA(2)(1) <= data(2)(1);
  BANK_DATA(2)(2) <= data(2)(2);
  BANK_DATA(2)(3) <= data(2)(3);
  BANK_COUNT(2) <= count(2);
  BANK_VALID(2) <= pyxhdl.bits_ifexp(count(2) /= to_unsigned(0, 3), '1', '0');
  BANK_FULL(2) <= pyxhdl.bits_ifexp(count(2) = to_unsigned(4, 3), '1', '0');
  update : process (CLK)
    variable push_sel : std_logic_vector(2 downto 0);
    variable purge_sel : std_logic_vector(2 downto 0);
  begin
    if rising_edge(CLK) then
      if RST_N /= '1' then
        count(0) <= to_unsigned(0, 3);
        data(0)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(0)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(0)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(0)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        count(1) <= to_unsigned(0, 3);
        data(1)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(1)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(1)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(1)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        count(2) <= to_unsigned(0, 3);
        data(2)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(2)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(2)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        data(2)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        push_sel := pyxhdl.cvt_bits(to_unsigned(0, 3));
        purge_sel := pyxhdl.cvt_bits(to_unsigned(0, 3));
        PUSHED <= pyxhdl.cvt_bits(to_unsigned(0, 3));
        PURGED <= pyxhdl.cvt_bits(to_unsigned(0, 3));
        DROPPED <= '0';
        RD_DATA <= pyxhdl.cvt_bits(to_unsigned(0, 8));
        RD_BANK <= to_unsigned(0, 2);
        RD_VALID <= '0';
      else
        PUSHED <= pyxhdl.cvt_bits(to_unsigned(0, 3));
        PURGED <= pyxhdl.cvt_bits(to_unsigned(0, 3));
        push_sel := pyxhdl.cvt_bits(to_unsigned(0, 3));
        purge_sel := pyxhdl.cvt_bits(to_unsigned(0, 3));
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(0, 2)) then
          count(0) <= to_unsigned(0, 3);
          data(0)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(0)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(0)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(0)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          PURGED(0) <= '1';
          purge_sel(0) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(0, 2)) then
            data(0)(0) <= PUSH_DATA;
            count(0) <= to_unsigned(1, 3);
            PUSHED(0) <= '1';
            push_sel(0) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(0, 2)) then
          data(0)(3) <= data(0)(2);
          data(0)(2) <= data(0)(1);
          data(0)(1) <= data(0)(0);
          data(0)(0) <= PUSH_DATA;
          if count(0) /= to_unsigned(4, 3) then
            count(0) <= count(0) + 1;
          end if;
          PUSHED(0) <= '1';
          push_sel(0) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(1, 2)) then
          count(1) <= to_unsigned(0, 3);
          data(1)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(1)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(1)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(1)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          PURGED(1) <= '1';
          purge_sel(1) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(1, 2)) then
            data(1)(0) <= PUSH_DATA;
            count(1) <= to_unsigned(1, 3);
            PUSHED(1) <= '1';
            push_sel(1) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(1, 2)) then
          data(1)(3) <= data(1)(2);
          data(1)(2) <= data(1)(1);
          data(1)(1) <= data(1)(0);
          data(1)(0) <= PUSH_DATA;
          if count(1) /= to_unsigned(4, 3) then
            count(1) <= count(1) + 1;
          end if;
          PUSHED(1) <= '1';
          push_sel(1) := '1';
        end if;
        if (PURGE = '1') and (PURGE_BANK = to_unsigned(2, 2)) then
          count(2) <= to_unsigned(0, 3);
          data(2)(0) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(2)(1) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(2)(2) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          data(2)(3) <= pyxhdl.cvt_bits(to_unsigned(0, 8));
          PURGED(2) <= '1';
          purge_sel(2) := '1';
          if (PUSH = '1') and (PUSH_BANK = to_unsigned(2, 2)) then
            data(2)(0) <= PUSH_DATA;
            count(2) <= to_unsigned(1, 3);
            PUSHED(2) <= '1';
            push_sel(2) := '1';
          end if;
        elsif (PUSH = '1') and (PUSH_BANK = to_unsigned(2, 2)) then
          data(2)(3) <= data(2)(2);
          data(2)(2) <= data(2)(1);
          data(2)(1) <= data(2)(0);
          data(2)(0) <= PUSH_DATA;
          if count(2) /= to_unsigned(4, 3) then
            count(2) <= count(2) + 1;
          end if;
          PUSHED(2) <= '1';
          push_sel(2) := '1';
        end if;
        DROPPED <= pyxhdl.bits_ifexp(((PUSH = '1') and (push_sel = pyxhdl.cvt_bits(to_unsigned(0, 3)))) or ((PURGE = '1') and (purge_sel = pyxhdl.cvt_bits(to_unsigned(0, 3)))), '1', '0');
        if (PUSH = '1') and (push_sel /= pyxhdl.cvt_bits(to_unsigned(0, 3))) and ((RD_VALID = '0') or (RD_READY = '1')) then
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
