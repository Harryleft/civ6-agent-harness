import Probes

namespace Runtime.ChoiceScope

def Complete (p : Probe) := p.civ ≠ none ∧ p.seed ≠ none ∧ p.turn ≠ none ∧ p.owner ≠ none
def Differs (w : World) (p : Probe) :=
  (∃ c, p.civ = some c ∧ c ≠ w.civ) ∨ (∃ s, p.seed = some s ∧ s ≠ w.seed) ∨
  (∃ t, p.turn = some t ∧ t ≠ w.turn) ∨ (∃ o, p.owner = some o ∧ o ≠ w.owner)

theorem scopeFields (w : World) (p : Probe) (s : Bool × Bool) :
    ((observe w p s).1 ↔ s.1 ∧ Complete p) ∧
    ((observe w p s).2 ↔ s.2 ∨ Differs w p) := by
  have field {α : Type} [BEq α] [LawfulBEq α] (v : Option α) (expected : α) (a : Bool × Bool) :
      ((compareField v expected a).1 ↔ a.1 ∧ v ≠ none) ∧
      ((compareField v expected a).2 ↔ a.2 ∨ ∃ x, v = some x ∧ x ≠ expected) := by
    cases v with
    | none => simp [compareField]
    | some x => by_cases same : x = expected <;> simp [compareField,same]
  simp only [observe,(field ..).1,(field ..).2,Complete,Differs,and_assoc,or_assoc]
  exact ⟨trivial,trivial⟩

def Conflict (w : World) (xs : List (Option Probe)) := ∃ p, some p ∈ xs ∧ Differs w p
def Readable (xs : List (Option Probe)) := ∀ r ∈ xs, ∃ p, r = some p ∧ Complete p

theorem scopeScan (w : World) (xs : List (Option Probe)) (s : Bool × Bool) :
    ((scan w xs s).1 ↔ s.1 ∧ Readable xs) ∧
    ((scan w xs s).2 ↔ s.2 ∨ Conflict w xs) := by
  induction xs generalizing s with
  | nil => simp [scan,Readable,Conflict]
  | cons r xs ih =>
    cases r with
    | none =>
      change ((scan w xs (false,s.2)).1 ↔ _) ∧ ((scan w xs (false,s.2)).2 ↔ _)
      simp [ih,Readable,Conflict]
    | some p =>
      change ((scan w xs (observe w p s)).1 ↔ _) ∧ ((scan w xs (observe w p s)).2 ↔ _)
      simp only [(ih _).1,(ih _).2,(scopeFields ..).1,(scopeFields ..).2]
      simp [Readable,Conflict,and_assoc]
      grind

def Window (xs : List (Option Probe)) := ∃ p, xs = [some p] ∧ Complete p

theorem scopeRead (w : World) (xs : List (Option Probe)) (bad : Bool) :
    ((readScope w xs bad).1 ↔ Window xs) ∧ ((readScope w xs bad).2 ↔ bad ∨ Conflict w xs) := by
  simp only [readScope,(scopeScan ..).1,(scopeScan ..).2,beq_iff_eq]
  cases xs with
  | nil => simp [Window]
  | cons r rs => simp [Window,Readable]; grind

theorem scopeWindow (w : World) (lo hi : List (Option Probe)) (bad : Bool) :
    ((bracket w lo hi bad).1 ↔ Window lo ∧ Window hi ∧ ¬bad ∧ ¬Conflict w lo ∧ ¬Conflict w hi) ∧
    ((bracket w lo hi bad).2 ↔ bad ∨ Conflict w lo ∨ Conflict w hi) := by
  simp only [bracket,Bool.and_eq_true,Bool.not_eq_true',← Bool.not_eq_true,
    (scopeRead ..).1,(scopeRead ..).2]
  grind

end Runtime.ChoiceScope
