import Std

/- A relaxation may choose a different option in every hidden world, ignore
   budgets, and take the per-group largest gain. The actual policy is shared.
   This file proves inequalities, not a refinement of the Python interpreter. -/
namespace Planning

theorem suffix {n : Nat} (chosen relaxed : Fin n → Nat)
    (h : ∀ i, chosen i ≤ relaxed i) :
    ∀ xs : List (Fin n), (xs.map chosen).sum ≤ (xs.map relaxed).sum := by
  intro xs
  induction xs with
  | nil => simp
  | cons x xs ih =>
    simp only [List.map_cons, List.sum_cons]
    exact Nat.add_le_add (h x) ih

theorem hit (goal left right : Nat) (h : left ≤ right) :
    (if goal ≤ left then 1 else 0 : Nat) ≤ (if goal ≤ right then 1 else 0 : Nat) := by
  split <;> split <;> omega

theorem weight (weight gain bound : Nat) (h : gain ≤ bound) :
    gain * weight ≤ bound * weight := Nat.mul_le_mul_right weight h

theorem worst (a b upperA upperB : Nat) (ha : a ≤ upperA) (hb : b ≤ upperB) :
    min a b ≤ min upperA upperB := by omega

-- A frontier covers every solution not already bounded by the incumbent.
theorem interval (value : Nat → Nat) (feasible : Nat → Prop)
    (best ceiling : Nat) (ok : feasible best)
    (frontier : Nat → Prop) (top : value best ≤ ceiling)
    (cover : ∀ p, feasible p → value p ≤ value best ∨ ∃ node, frontier node ∧ value p ≤ node)
    (bound : ∀ node, frontier node → node ≤ ceiling) :
    (∃ p, feasible p ∧ value p = value best) ∧
    (∀ p, feasible p → value p ≤ ceiling) ∧
    (ceiling = value best → ∀ p, feasible p → value p ≤ value best) := by
  have h : ∀ p, feasible p → value p ≤ ceiling := by
    intro p hp
    rcases cover p hp with held | ⟨node, member, upper⟩
    · exact Nat.le_trans held top
    · exact Nat.le_trans upper (bound node member)
  exact ⟨⟨best, ok, rfl⟩, h, fun eq => eq ▸ h⟩

theorem freeInformation (bi bu ii iu blind informed : Nat)
    (b : bi ≤ blind ∧ blind ≤ bu) (i : ii ≤ informed ∧ informed ≤ iu)
    (canIgnore : blind ≤ informed) :
    ii - bu ≤ informed - blind ∧ informed - blind ≤ iu - bi := by omega

theorem earlierStation (deadline early late : Nat) (h : early ≤ late) :
    deadline - late ≤ deadline - early := by omega

end Planning

#print axioms Planning.suffix
#print axioms Planning.hit
#print axioms Planning.weight
#print axioms Planning.worst
#print axioms Planning.interval
#print axioms Planning.freeInformation
#print axioms Planning.earlierStation

namespace Planning

/- One action must work for every reply indistinguishable before the action.
   The input sets must already cover all legal choices and replies. This does
   not certify the graph generator or any native rule. -/
def winsBy {Action Reply : Type} (finish : Action → Reply → Nat) (d : Nat) : Prop :=
  ∃ a, ∀ r, finish a r ≤ d

theorem guaranteeInterval {Action Reply : Type}
    (lo finish hi : Action → Reply → Nat) (L U : Nat)
    (sound : ∀ a r, lo a r ≤ finish a r ∧ finish a r ≤ hi a r)
    (exclude : ∀ a, ∃ r, L ≤ lo a r)
    (witness : ∃ a, ∀ r, hi a r ≤ U) :
    winsBy finish U ∧ (∀ d, d < L → ¬ winsBy finish d) := by
  constructor
  · obtain ⟨a, h⟩ := witness
    exact ⟨a, fun r => Nat.le_trans (sound a r).2 (h r)⟩
  · intro d earlier win
    obtain ⟨a, h⟩ := win
    obtain ⟨r, bad⟩ := exclude a
    exact Nat.not_le_of_gt earlier (Nat.le_trans bad (Nat.le_trans (sound a r).1 (h r)))

-- Binary folds compose sound child intervals across actions and observations.
theorem eventFold (a b l₁ l₂ u₁ u₂ : Nat)
    (p : l₁ ≤ a ∧ a ≤ u₁) (q : l₂ ≤ b ∧ b ≤ u₂) :
    (min l₁ l₂ ≤ min a b ∧ min a b ≤ min u₁ u₂) ∧
    (max l₁ l₂ ≤ max a b ∧ max a b ≤ max u₁ u₂) := by omega

end Planning

#print axioms Planning.guaranteeInterval
#print axioms Planning.eventFold
