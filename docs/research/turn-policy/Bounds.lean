import Std

/- The three targets are fixed. x, y, z are additional thresholds above
   one vote, not enemy vote totals. The competition proposal is held fixed. -/
namespace Congress

def reaches (a b c x y z : Nat) : Prop :=
  z < c ∧ (x < a ∨ y < b)

def covers (a b c r : Nat) : Prop :=
  ∀ x y z : Nat, x + y + z ≤ r → reaches a b c x y z

theorem exact_radius (a b c r : Nat) :
    covers a b c r ↔ r < c ∧ r < a + b := by
  constructor
  · intro h
    have hz := h 0 0 c
    have hxy := h a b 0
    unfold reaches at *
    omega
  · intro h x y z hsum
    unfold reaches
    omega

-- BW204 cumulative prices. The last branch is used only for n = 10.
def cost (n : Nat) : Nat :=
  [0,0,4,12,24,40,60,84,112,144,180][n]?.getD 180

def legal (a b c : Nat) : Prop :=
  1 ≤ a ∧ a ≤ 10 ∧ 1 ≤ b ∧ b ≤ 10 ∧ 1 ≤ c ∧ c ≤ 10 ∧
    cost a + cost b + cost c ≤ 219

-- Supporting lines of the discrete price curve at 4/5 and 9/10.
theorem lines : ∀ i : Fin 11,
    16 * i.val ≤ cost i.val + 40 ∧ 36 * i.val ≤ cost i.val + 180 := by
  decide

theorem lower_cost (a b c r : Nat) (hl : legal a b c) (h : covers a b c r) :
    52 * (r + 1) ≤ cost a + cost b + cost c + 260 := by
  have hr := (exact_radius ..).mp h
  unfold legal at hl
  have ha := lines ⟨a, by omega⟩
  have hb := lines ⟨b, by omega⟩
  have hc := lines ⟨c, by omega⟩
  simp only at ha hb hc
  omega

theorem optimal :
    legal 4 5 9 ∧ covers 4 5 9 8 ∧ cost 4 + cost 5 + cost 9 = 208 ∧
    ∀ a b c r, legal a b c → covers a b c r →
      r ≤ 8 ∧ (r = 8 → 208 ≤ cost a + cost b + cost c) := by
  refine ⟨by unfold legal; decide, (exact_radius ..).mpr (by decide), by decide, ?_⟩
  intro a b c r hl h
  have := lower_cost a b c r hl h
  unfold legal at hl
  omega

end Congress

namespace Race
-- Half light-years. 23 at T218, goal 33.5. Two steps at speed 2,
-- then at most two primary increments and one late backup increment.
def distance (primary backup : Nat) : Nat :=
  46 + 4 + 4 + (4 + 2 * primary) + (4 + 2 * primary + 2 * backup)

theorem by_deadline (primary backup : Nat) :
    67 ≤ distance primary backup ↔ 3 ≤ 2 * primary + backup := by
  unfold distance
  omega

theorem no_earlier (primary : Nat) (limit : primary ≤ 2) :
    46 + 4 + 4 + (4 + 2 * primary) < 67 := by omega

theorem reserve :
    67 ≤ distance 2 0 ∧ distance 1 0 < 67 ∧ 67 ≤ distance 1 1 ∧
    distance 0 1 < 67 := by decide

end Race

#print axioms Congress.optimal
#print axioms Race.by_deadline
#print axioms Race.no_earlier
#print axioms Race.reserve

namespace Race
-- Across two scenarios the same first decision must be used. A backup choice
-- can differ only if the observations distinguish normal and impaired service.
theorem information_bound (first normal impaired : Nat)
    (hf : first ≤ 2) (hn : normal ≤ 1) (hi : impaired ≤ 1)
    (ok : 67 ≤ distance first normal)
    (loss : 67 ≤ distance (first - 1) impaired) :
    first = 2 ∧ impaired = 1 ∧ 5 ≤ 2 * first + normal + impaired ∧
      (normal = impaired → 2 * first + normal + impaired = 6) := by
  rw [by_deadline] at ok loss
  omega

end Race
#print axioms Race.information_bound

-- Finite scenario counts. A plan that works without an observation is also
-- feasible after it. Each conditional optimizer upper-bounds that plan's score.
theorem refinement (oldLeft oldRight bestLeft bestRight : Nat)
    (left : oldLeft ≤ bestLeft) (right : oldRight ≤ bestRight) :
    oldLeft + oldRight ≤ bestLeft + bestRight := by omega

-- If a symmetric signal is correct p/q of the time in every cell,
-- this fixed two-plan switch beats the best constant iff p/q > 150/221.
theorem break_even (p q : Nat) (h : p ≤ q) :
    648 * q < 790 * p + 348 * (q - p) ↔ 150 * q < 221 * p := by omega
#print axioms break_even
