import Receipt

namespace Runtime.Ingress
open Runtime.Data

-- Input to the Python object_pairs_hook, not a dict. String escapes have
-- already been resolved. Invalid UTF-8, unencodable surrogates, lexical
-- errors and resource failures are represented by none at the frame edge.
-- The exponent is checked after rounding to binary64, including overflow.
def finite (bits : UInt64) := bits.toNat / (2^52) % 2048 != 2047

mutual
  def strict : Value → Bool
    | .floating b => finite b
    | .array xs => elements xs
    | .object fs => members fs && (decodePairs [] fs).isSome
    | _ => true

  def elements : List Value → Bool
    | [] => true
    | x :: xs => strict x && elements xs

  def members : List (String × Value) → Bool
    | [] => true
    | (_,x) :: xs => strict x && members xs
end

inductive Within : Value → Value → Prop where
  | here (v) : Within v v
  | item {v x xs} : x ∈ xs → Within v x → Within v (.array xs)
  | field {v k x fs} : (k,x) ∈ fs → Within v x → Within v (.object fs)

def Safe : Value → Prop
  | .object fields => (fields.map Prod.fst).Nodup
  | .floating bits => bits.toNat / (2^52) % 2048 < 2047
  | _ => True

def Everywhere (tree : Value) := ∀ v, Within v tree → Safe v

theorem keysExact (fields : List (String × Value)) :
    (decodePairs [] fields).isSome = true ↔ (fields.map Prod.fst).Nodup := by
  rw [strictObject _ _ (by simp)]
  simp

theorem finiteExact (bits : UInt64) :
    finite bits = true ↔ Safe (.floating bits) := by
  simp [finite,Safe]
  omega

theorem elementsExact (xs : List Value) :
    elements xs = true ↔ ∀ x ∈ xs, strict x = true := by
  induction xs with
  | nil => simp [elements]
  | cons x xs ih => simp [elements,ih]

theorem membersExact (fs : List (String × Value)) :
    members fs = true ↔ ∀ k x, (k,x) ∈ fs → strict x = true := by
  induction fs with
  | nil => simp [members]
  | cons pair fs ih =>
    obtain ⟨k,x⟩ := pair
    rw [members,Bool.and_eq_true,ih]
    constructor
    · rintro ⟨first,rest⟩ n v hv
      rcases List.mem_cons.mp hv with eq | mem
      · have := (Prod.mk.inj eq).2
        exact this.symm ▸ first
      · exact rest n v mem
    · intro h
      exact ⟨h k x (by simp),fun n v hv => h n v (by simp [hv])⟩

theorem safeDescendant {v tree : Value} (p : Within v tree) (ok : strict tree = true) :
    Safe v := by
  induction p with
  | here =>
    cases v <;> simp_all [Safe,strict,finiteExact,keysExact]
  | item mem _ ih => exact ih ((elementsExact _).mp ok _ mem)
  | field mem _ ih =>
    rw [strict,Bool.and_eq_true] at ok
    exact ih ((membersExact _).mp ok.1 _ _ mem)

theorem acceptClean (tree : Value) : Everywhere tree → strict tree = true := by
  apply Value.rec (motive_1 := fun t => Everywhere t → strict t = true)
    (motive_2 := fun xs => ∀ x ∈ xs, Everywhere x → strict x = true)
    (motive_3 := fun fs => ∀ k x, (k,x) ∈ fs → Everywhere x → strict x = true)
    (motive_4 := fun kv => Everywhere kv.2 → strict kv.2 = true)
  · intro; rfl
  · intro _ _; rfl
  · intro _ _; rfl
  · intro b ok; exact (finiteExact b).mpr (ok _ (.here _))
  · intro _ _; rfl
  · intro xs ih ok
    exact (elementsExact xs).mpr fun x hx => ih x hx fun _ p => ok _ (.item hx p)
  · intro fs ih ok
    rw [strict,Bool.and_eq_true,keysExact,membersExact]
    exact ⟨fun k x hx => ih k x hx fun _ p => ok _ (.field hx p),ok _ (.here _)⟩
  · simp
  · intro x xs ih rest y hy
    rcases List.mem_cons.mp hy with rfl | h
    · exact ih
    · exact rest y h
  · simp
  · intro pair fs ih rest k x h
    rcases List.mem_cons.mp h with eq | mem
    · subst pair; exact ih
    · exact rest _ _ mem
  · intro k x h; exact h

theorem nestedExact (tree : Value) : strict tree = true ↔ Everywhere tree :=
  ⟨fun ok _ p => safeDescendant p ok, acceptClean tree⟩

def parse : Option Value → Option Value
  | none => none
  | some v => if strict v then some v else none

theorem parsedExact (raw : Option Value) (tree : Value) :
    parse raw = some tree ↔ raw = some tree ∧ Everywhere tree := by
  cases raw with
  | none => simp [parse]
  | some v =>
    rw [parse]
    split <;> simp_all [nestedExact] <;> grind

theorem strictReceipt (id : Nat) (raw : Option Value) :
    read id (parse raw) = true ↔
    ∃ v, raw = some v ∧ Everywhere v ∧ Receipt v id := by
  simp [readExact,parsedExact,and_assoc]

#print axioms nestedExact
#print axioms parsedExact
#print axioms strictReceipt
end Runtime.Ingress
