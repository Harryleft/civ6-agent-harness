import CityReads

namespace Runtime.CityReads

-- Unit spacing suffices for exact binary64 representation of these
-- nonnegative Python integers. The first binade with spacing two is excluded.
theorem cityNumber (n : Int) :
    acceptCity n ↔ 0 ≤ n ∧ (n = 0 ∨ n.toNat.log2 < 53) := by
  by_cases zero : n.toNat = 0
  · unfold acceptCity
    omega
  · rw [Nat.log2_lt zero]
    unfold acceptCity
    omega

theorem worldRechecked (w : World) (known : Bool) (last : Option World) :
    stable known w last ↔ known ∧ last = some w := by
  cases w
  cases last with
  | none => simp [stable]
  | some a => cases a; simp [stable,and_assoc]

theorem reportScope (w : World) (last : Option World) (known ok scope missing : Bool) :
    let result := report ok (stable known w last) scope missing
    (result.2 ↔ ok ∧ known ∧ last = some w ∧ scope) ∧
    (result.1 = .ready ↔ result.2 ∧ ¬missing) ∧
    (result.1 = .incomplete ↔ result.2 ∧ missing) ∧
    (result.1 = .unknown ↔ ¬result.2) := by
  simp only [report, Bool.and_eq_true, worldRechecked]
  split <;> cases missing <;> simp_all <;> grind

theorem firstEnumeration (me : Nat) (seen : List Nat) (xs : List City) :
    first me seen xs ↔ (xs.map City.key).Nodup ∧
      ∀ c ∈ xs, c.owner = me ∧ c.key ∉ seen := by
  induction xs generalizing seen with
  | nil => simp [first]
  | cons c cs ih =>
    simp [first, ih, List.nodup_cons, List.mem_map]
    grind

theorem secondEnumeration (me : Nat) (seen : List Nat) (xs : List City) :
    second me seen xs ↔ seen.Perm (xs.map City.key) ∧ ∀ c ∈ xs, c.owner = me := by
  induction xs generalizing seen with
  | nil => simp [second]
  | cons c cs ih =>
    simp only [second,Bool.and_eq_true,List.contains_iff_mem,beq_iff_eq,ih,List.map_cons,
      List.forall_mem_cons]
    constructor
    · rintro ⟨⟨member,owner⟩,perm,rest⟩
      exact ⟨(List.perm_cons_erase member).trans (perm.cons _),owner,rest⟩
    · rintro ⟨perm,owner,rest⟩
      have member : c.key ∈ seen := perm.mem_iff.mpr (by simp)
      exact ⟨⟨member,owner⟩,((List.perm_cons_erase member).symm.trans perm).cons_inv,rest⟩

def selected (wanted : Option Nat) (xs : List City) :=
  xs.filter (fun c => wanted.isNone || wanted == some c.key)

theorem growthRechecked (w : World) (last : Option World) (known ok missing : Bool)
    (wanted : Option Nat) (xs ys : List City) :
    let a := selected wanted xs
    let b := selected wanted ys
    (growth w last known ok missing wanted xs ys).2 ↔
      known ∧ last = some w ∧ ok ∧ (wanted = none ∨ a ≠ []) ∧
      (a.map City.key).Nodup ∧ (a.map City.key).Perm (b.map City.key) ∧
      (∀ c ∈ a, c.owner = w.player) ∧ (∀ c ∈ b, c.owner = w.player) := by
  simp [growth,selected,(reportScope ..).1,firstEnumeration,secondEnumeration]
  grind

theorem growthRequested (w : World) (last : Option World) (known ok missing : Bool)
    (id : Nat) (xs ys : List City)
    (shown : (growth w last known ok missing (some id) xs ys).2) :
    (selected (some id) xs).map City.key = [id] ∧
    (selected (some id) ys).map City.key = [id] := by
  obtain ⟨_,_,_,wanted,distinct,perm,_,_⟩ := (growthRechecked ..).mp shown
  have one : (selected (some id) xs).map City.key = [id] := by
    have all : ∀ k ∈ (selected (some id) xs).map City.key, k = id := by
      simp [selected]
      grind
    have many : (selected (some id) xs).map City.key ≠ [] := by simpa using wanted
    generalize (selected (some id) xs).map City.key = keys at *
    cases keys with
    | nil => contradiction
    | cons h t => cases t <;> simp_all [List.nodup_cons] <;> grind
  exact ⟨one, List.perm_singleton.mp (one ▸ perm.symm)⟩

theorem workforceRechecked (me : Nat) (a b : List Detail) :
    manage me a b ↔ ∃ d, a = [d] ∧ b = [d] ∧ d.owner = me := by
  unfold manage
  split
  · rename_i x y
    cases x; cases y
    simp
    grind
  · grind

end Runtime.CityReads
