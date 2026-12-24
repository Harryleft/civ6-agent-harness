import Lexemes

namespace Runtime.Json

-- Positional specification, independent of the left-to-right accumulator.
def baseTen : Chars → Nat
  | [] => 0
  | d :: ds => (d.toNat - 48) * 10^ds.length + baseTen ds

theorem decimalFold (ds : Chars) (start : Nat) :
    ds.foldl (fun n d => n * 10 + (d.toNat - 48)) start =
      start * 10^ds.length + baseTen ds := by
  induction ds generalizing start with
  | nil => simp [baseTen]
  | cons d ds ih =>
    simp only [List.foldl_cons,ih,List.length_cons,baseTen,Nat.add_mul,Nat.mul_assoc,Nat.add_assoc]
    rw [Nat.pow_succ']

theorem decimalExact (ds : Chars) : decimal ds = baseTen ds := by
  simpa [decimal] using decimalFold ds 0

theorem digitBound (d : Char) (ok : d.isDigit) : d.toNat - 48 < 10 := by
  simp [Char.isDigit,UInt32.le_iff_toNat_le,ge_iff_le] at ok
  omega

theorem coefficientBound (ds : Chars) (digits : ∀ d ∈ ds, d.isDigit = true) :
    decimal ds < 10^ds.length := by
  rw [decimalExact]
  induction ds with
  | nil => decide
  | cons d ds ih =>
    have digit := digitBound d (digits d (by simp))
    have less := ih (fun c h => digits c (by simp [h]))
    have hi := Nat.mul_le_mul_right (10^ds.length) (show d.toNat - 48 ≤ 9 by omega)
    rw [baseTen,List.length_cons,Nat.pow_succ']
    omega

-- At exactly the midpoint only the even endpoint is permitted. Otherwise
-- the closest endpoint is strict. Both directions include a zero remainder.
def Rounded (a b n : Nat) : Prop :=
  (n = a / b ∧ (2 * (a % b) < b ∨ (2 * (a % b) = b ∧ n % 2 = 0))) ∨
  (n = a / b + 1 ∧ (2 * (a % b) > b ∨ (2 * (a % b) = b ∧ n % 2 = 0)))

theorem nearestExact (a b n : Nat) :
    nearest a b = n ↔ Rounded a b n := by
  simp [nearest,Rounded]
  split <;> omega

theorem nearestDistance (a b : Nat) (pos : 0 < b) :
    let n := nearest a b
    2 * a ≤ 2 * (b * n) + b ∧ 2 * (b * n) ≤ 2 * a + b ∧
      ((2 * a = 2 * (b * n) + b ∨ 2 * (b * n) = 2 * a + b) → n % 2 = 0) := by
  have h := Nat.div_add_mod a b
  have small := Nat.mod_lt a pos
  simp only [nearest]
  split
  · simp only [Nat.mul_add,Nat.mul_one]
    rename_i up
    simp at up
    omega
  · rename_i down
    simp at down
    omega

def HexValue (d : Char) (n : Nat) : Prop :=
  (48 ≤ d.toNat ∧ d.toNat ≤ 57 ∧ n = d.toNat - 48) ∨
  (65 ≤ d.toNat ∧ d.toNat ≤ 70 ∧ n = d.toNat - 55) ∨
  (97 ≤ d.toNat ∧ d.toNat ≤ 102 ∧ n = d.toNat - 87)

theorem hexExact (c : Char) (n : Nat) : hex c = some n ↔ HexValue c n := by
  simp [hex,HexValue,Char.le_def,UInt32.le_iff_toNat_le]
  repeat' split
  all_goals simp_all <;> omega

theorem quadExact (a b c d : Char) (n : Nat) :
    quad a b c d = some n ↔ ∃ w x y z, HexValue a w ∧ HexValue b x ∧
      HexValue c y ∧ HexValue d z ∧ n = ((w * 16 + x) * 16 + y) * 16 + z := by
  simp only [quad,Bind.bind,Option.bind_eq_some_iff,hexExact,pure,Pure.pure,Option.some.injEq]
  constructor
  · rintro ⟨w,h,x,i,y,j,z,k,q⟩
    exact ⟨w,x,y,z,h,i,j,k,by omega⟩
  · rintro ⟨w,x,y,z,h,i,j,k,q⟩
    exact ⟨w,h,x,i,y,j,z,k,by omega⟩

end Runtime.Json
