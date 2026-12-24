import ScopeWire

namespace Runtime.ChoiceScope
open Runtime.Transport Runtime.ChoiceOutput

structure Start where
  raw : RawProbe
  expected : Option (String × Int)
  token : String
  packets : List Transport.Packet
  done : Bool

def printed (x : Start) := [joinField "ACTION_SCOPE" (payload x.raw),"---END---"]
def FramedStart (x : Start) := Channel x.token (printed x) x.packets x.done

-- Integers representable by binary64, including signed zero treated as zero.
-- The significand has at most 53 bits, the greatest exponent here is 1023-52.
def fits (n : Int) := (List.range 972).any fun e =>
  n.natAbs % 2^e == 0 && decide (n.natAbs / 2^e < 2^53)

theorem exactSeed (n : Int) :
    fits n ↔ ∃ mantissa exponent : Nat, exponent ≤ 971 ∧ mantissa < 2^53 ∧
      n.natAbs = mantissa * 2^exponent := by
  simp only [fits,List.any_eq_true,List.mem_range,Bool.and_eq_true,beq_iff_eq,decide_eq_true_eq]
  constructor
  · rintro ⟨e,cap,divisible,small⟩
    refine ⟨_,e,by omega,small,?_⟩
    have := Nat.mod_add_div n.natAbs (2^e)
    rw [divisible,Nat.zero_add,Nat.mul_comm] at this
    exact this.symm
  · rintro ⟨m,e,cap,small,eq⟩
    refine ⟨e,by omega,?_⟩
    rw [eq,Nat.mul_mod_left,Nat.mul_div_cancel _ (by exact Nat.pow_pos (by decide))]
    exact ⟨rfl,small⟩

def prepare (x : Start) : Option World := do
  let lines ← runPackets x.token x.packets
  let [some p] := readRows "ACTION_SCOPE|" lines | none
  let civ ← p.civ
  let seed ← p.seed
  let turn ← p.turn
  let owner ← p.owner
  guard (fits seed && decide (turn ≤ 9007199254740991) && x.expected.all (· == (civ,seed)))
  return ⟨civ,seed,turn,owner⟩

def Prepared (x : Start) (w : World) :=
  x.done ∧ x.raw.value.civ = some w.civ ∧ x.raw.value.seed = some w.seed ∧
  x.raw.value.turn = some w.turn ∧ x.raw.value.owner = some w.owner ∧
  (∃ m e : Nat, e ≤ 971 ∧ m < 2^53 ∧ w.seed.natAbs = m * 2^e) ∧
  w.turn ≤ 9007199254740991 ∧ (x.expected = none ∨ x.expected = some (w.civ,w.seed))

theorem prepareExact (x : Start) (w : World) (h : FramedStart x) :
    prepare x = some w ↔ Prepared x w := by
  have row := probeDecoded x.raw "ACTION_SCOPE" (by decide)
  have visible : (printed x).filter (· != "---END---") = [joinField "ACTION_SCOPE" (payload x.raw)] := by
    have different : joinField "ACTION_SCOPE" (payload x.raw) ≠ "---END---" := by
      intro eq
      have len := congrArg (fun s : String => s.toList.length) eq
      simp [joinField] at len
    simp [printed,different]
  have one : readRows "ACTION_SCOPE|" [joinField "ACTION_SCOPE" (payload x.raw)] = [some x.raw.value] := by
    have starts : (joinField "ACTION_SCOPE" (payload x.raw)).startsWith "ACTION_SCOPE|" :=
      String.startsWith_string_iff.mpr (by unfold joinField; rw [String.toList_append]; exact List.prefix_append ..)
    simp [readRows,starts,row]
  unfold prepare Prepared
  rw [channelExact _ _ _ _ h,visible]
  cases done : x.done with
  | false => simp
  | true =>
    rw [← exactSeed]
    cases w
    cases exp : x.expected <;>
      simp [one,Bind.bind,Option.bind_eq_some_iff,guard,and_assoc] <;> grind

end Runtime.ChoiceScope
