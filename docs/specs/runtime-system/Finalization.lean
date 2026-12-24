import FinishPlan

namespace Runtime.Finalize
open Runtime.Project

theorem unsentExact (x : Facts) :
    unsent x = true ↔ x.current ∧ x.continued = false ∧ x.submitted ≠ some true ∧
    x.external = false ∧ ((x.entered = false ∧ (x.audited ∨ x.failed)) ∨
      (x.counted ∧ x.sent = false)) := by
  simp [unsent,Effects.zero]
  grind

theorem ownedUnknown (x : Facts) (active : x.current = true) (ordinary : x.recovery = false)
    (owned : x.owned = true) :
    plan x = .unknown ∧ ∀ completed live, delivers x true completed true live = false := by
  simp [plan,active,ordinary,owned,delivers]

theorem retireExact (x : Facts) :
    plan x = .retire ↔ x.current ∧ x.confirmed ∧ x.recovery ∧
      ((x.loading ∧ x.checkpoint) ∨ (x.loading = false ∧ x.restarted)) := by
  unfold plan
  split <;> simp_all <;> grind

theorem olderExact (x : Facts) (completed owner active : Bool) :
    delivers x false completed owner active = true ↔
      (plan x = .retire ∧ active) ∨
      (plan x ≠ .retire ∧ completed ∧ owner = false) := by
  cases h : plan x <;> simp [delivers,h]

-- For a fresh request, distinguish discard from a receipt that includes
-- an unsent confirmation. The latter carries its own client correlation.
def Pairing (x : Facts) := x.entered = false ∧ x.client ∧ x.overlap ∧ (x.confirmed ∨ x.started)
def Superseded (x : Facts) :=
  x.entered = false ∧ (x.continued ∨ (x.owners ∧ x.client = false) ∨
    (x.client = false ∧ x.recovery ∧ x.submitted = some false ∧ x.other))

theorem includeExact (x : Facts) (current : x.current = true) (normal : plan x ≠ .retire) :
    plan x = .include ↔ x.owned = false ∧
      (Pairing x ∨ (¬ Superseded x ∧ x.uncertain = false)) := by
  simp only [plan,Pairing,Superseded,current] at *
  grind

theorem dispositionExact (x : Facts) (current : x.current = true) (normal : plan x ≠ .retire)
    (free : x.owned = false) (solo : ¬ Pairing x) :
    (plan x = .discard ↔ Superseded x) ∧
    (plan x = .refuse ↔ ¬ Superseded x ∧ x.uncertain ∧ unsent x) ∧
    (plan x = .unknown ↔ ¬ Superseded x ∧ x.uncertain ∧ unsent x = false) := by
  simp [plan,Pairing,Superseded,current,free] at *
  grind (splits := 24)

def recoveryName (c : Contract) := c.name == "restart_and_load" || c.name == "restart_run"

set_option maxRecDepth 8192 in
set_option maxHeartbeats 4000000 in
theorem recoveryNames : entries.all (fun c => recoveryName c == (c.kind == .recovery)) = true := by
  decide

theorem allFinalizations (c : Contract) (registered : c ∈ entries)
    (x : Facts) (category : x.recovery = recoveryName c)
    (normal : c.kind ≠ .recovery) (current : x.current = true) (active : Bool) :
    delivers x true false x.owned active = true ↔ x.owned = false ∧
      (Pairing x ∨ (¬ Superseded x ∧ x.uncertain = false)) := by
  have eq := eq_of_beq (List.all_eq_true.mp recoveryNames c registered)
  have no : plan x ≠ .retire := by simp [retireExact,category,eq,normal]
  rw [← includeExact x current no]
  cases p : plan x <;> simp_all [delivers]

theorem enteredUncertain (x : Facts) (ordinary : x.recovery = false)
    (current : x.current = true) (entered : x.entered = true)
    (uncertain : x.uncertain = true) (possible : x.external ∨ x.sent ∨ x.continued) :
    plan x = .unknown := by
  have no : unsent x = false := by rw [← Bool.not_eq_true,unsentExact]; grind
  simp [plan,ordinary,current,entered,uncertain,no]

end Runtime.Finalize
