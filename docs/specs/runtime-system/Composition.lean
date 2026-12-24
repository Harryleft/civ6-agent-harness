import Gates

namespace Runtime.Admission
open Runtime.Project Runtime.Business

-- Facts are evaluated at the corresponding check. In particular the
-- congress and confirmation results need not have been known beforehand.
def conflicts (p : Permissions) (s : Facts) : Bool :=
  (s.hasEntry && !s.sameEntry && !p.action) ||
  (s.hasEntity && !s.originalOrProduction && !(s.unit && s.unitCommand) &&
    s.stillPending &&
    (s.extension || (s.unit && s.skipUnits) || (s.city && s.sameCity) ||
     ((s.contribution || s.exclusive) && !p.action) ||
     (s.unit && s.hasUnitId && (s.pillage || s.sameSlot || s.contribution))))

theorem actionExact (p : Permissions) (s : Facts) : pythonAction p s = conflicts p s := by
  unfold pythonAction conflicts
  grind

def barred (p : Permissions) (s : Facts) : Bool :=
  (s.handoff && !p.handoff) || (s.save && !p.save) || (s.popup && !p.popup) || (s.replacement && !p.replacement) ||
  (s.diplomacy && !p.diplomacy) || (s.turn && !p.turn) ||
  (s.congress && s.congressRefuses && !p.congress) || conflicts p s

-- The implementation skips polling congress while a popup/replacement/save
-- is pending. That shortcut relies on a non-local fact about the registry.
def compatible (p : Permissions) : Bool :=
  !(p.save || p.replacement || p.popup) || p.congress

set_option maxRecDepth 4096 in
set_option maxHeartbeats 2000000 in
theorem compatibleAll : entries.all (fun c => compatible (flags c.expected)) = true := by
  decide +kernel

theorem guardLaw (p : Permissions) (s : Facts) (ro io : Bool) (h : compatible p = true) :
    pythonGate ro io p s = (!ro && io && barred p s) := by
  unfold pythonGate
  rw [actionExact]
  unfold compatible at h
  unfold barred
  grind (splits := 24)

theorem gateExact (c : Contract) (hc : c ∈ entries) (s : Facts) :
    pythonGate c.readOnly c.gameIO (flags c.allowed) s =
      (!c.readOnly && c.gameIO && barred (flags c.expected) s) := by
  have rule := entryOK c hc
  simp only [kindOK, Bool.and_eq_true, beq_iff_eq] at rule
  rw [rule.2]
  exact guardLaw _ _ _ _ (List.all_eq_true.mp compatibleAll c hc)

-- Control endpoints have different observations. In particular the "pending"
-- bit refers to server memory, not the separate durable recovery record.
structure AtBoundary where
  gate : Facts
  receipt : Bool
  orphan : Bool
  witness : Bool
  conflict : Bool
  interrupted : Bool
  validId : Bool
  sameId : Bool
  memory : List Bool
  delivery : Option Nat
  attempt : Attempt
  child : Reply

inductive Decision where
  | blocked (yes : Bool)
  | acknowledge (receipt : Option Nat)
  | eligibleWitness (yes : Bool)
  | memoryPending (yes : Bool)
  | continueAfter (yes : Bool)
  deriving DecidableEq

def sensitive (c : Contract) :=
  c.name == "get_game_snapshot" || c.name == "get_decision_context"

-- The ordinary path starts after input validation and successful claim.
-- Batch compares one child's continuation rule. Handoff uses the ordinary
-- gate only after the seat checks have admitted the call.
def observed (c : Contract) (x : AtBoundary) : Decision :=
  match c.kind with
  | .ack => .acknowledge (endpoint x.delivery x.attempt false none).reported
  | .status => .memoryPending (pythonHasPending x.memory)
  | .probe => .eligibleWitness (pythonWitness x.witness x.conflict x.interrupted x.validId x.sameId)
  | _ =>
    if c.name == "hotseat_actions" then .continueAfter (go x.child)
    else .blocked ((c.gameIO && ((x.orphan && sensitive c) ||
           pythonReject c.readOnly x.receipt x.orphan (c.kind == .recovery))) ||
           pythonGate c.readOnly c.gameIO (flags c.allowed) x.gate)

def expected (c : Contract) (x : AtBoundary) : Decision :=
  match c.kind with
  | .ack => .acknowledge (if x.attempt.valid && x.attempt.finish == .returned &&
                  x.delivery == some x.attempt.id then some x.attempt.id else none)
  | .status => .memoryPending (decide (true ∈ x.memory))
  | .probe => .eligibleWitness (x.sameId && x.validId && x.witness && !x.interrupted && !x.conflict)
  | _ =>
    if c.name == "hotseat_actions" then .continueAfter
      (match x.child with
        | r => !r.flagged && (if r.structured then
            !r.receipt && !r.failed && r.valid && !r.coded && r.good &&
              (r.readOnly || (r.action && r.confirmed)) else r.readOnly))
    else .blocked (c.gameIO && ((sensitive c && x.orphan) ||
           (!c.readOnly && (x.receipt || (x.orphan && c.kind != .recovery) ||
            barred (flags c.expected) x.gate))))

theorem journalGate (ro io receipt orphan recovery sensitive domain : Bool) :
    ((io && ((orphan && sensitive) || pythonReject ro receipt orphan recovery)) ||
        (!ro && io && domain)) =
      (io && ((sensitive && orphan) || (!ro && (receipt || (orphan && !recovery) || domain)))) := by
  unfold pythonReject
  grind

theorem decisionExact (c : Contract) (hc : c ∈ entries) (x : AtBoundary) :
    observed c x = expected c x := by
  unfold observed expected
  rw [gateExact c hc]
  have ack : (endpoint x.delivery x.attempt false none).reported =
      (if x.attempt.valid && x.attempt.finish == .returned && x.delivery == some x.attempt.id
        then some x.attempt.id else none) := by
    rw [transactionExact]
    cases h : x.attempt.finish <;> simp [Attempt.durable, h]
  have status : pythonHasPending x.memory = decide (true ∈ x.memory) := by
    rw [Bool.eq_iff_iff]; simp [pythonHasPending]
  have probe : pythonWitness x.witness x.conflict x.interrupted x.validId x.sameId =
      (x.sameId && x.validId && x.witness && !x.interrupted && !x.conflict) := by
    rw [Bool.eq_iff_iff, probeGuardExact]
    simp only [Bool.and_eq_true, Bool.not_eq_true']
    grind
  have batch : go x.child = (!x.child.flagged && (if x.child.structured then
        !x.child.receipt && !x.child.failed && x.child.valid && !x.child.coded && x.child.good &&
        (x.child.readOnly || (x.child.action && x.child.confirmed)) else x.child.readOnly)) := by
    rw [Bool.eq_iff_iff, continueExact]
    unfold permitsNext
    split <;> simp <;> grind
  simp only [journalGate, bne, ack, status, probe, batch]

-- Every position in an arbitrary finite trace can have fresh gate facts.
-- Only decisions are compared. No assumption that engine effects are correct.
abbrev Point := {c : Contract // c ∈ entries} × AtBoundary

theorem policyTrace (xs : List Point) :
    xs.map (fun u => observed u.1.val u.2) = xs.map (fun u => expected u.1.val u.2) := by
  exact List.map_congr_left (fun x _ => decisionExact x.1.val x.1.property x.2)

#print axioms actionExact
#print axioms compatibleAll
#print axioms gateExact
#print axioms decisionExact
#print axioms policyTrace
end Runtime.Admission

namespace Runtime.Admission
open Runtime.Project

-- A batch label cannot accidentally bypass the journal gate for a write.
set_option maxRecDepth 4096 in
theorem batchClass : entries.all (fun c => c.name != "hotseat_actions" || c.kind == .group) = true := by
  decide +kernel

theorem conflictToGate (w : World) (fs : List Frame) (i : Nat)
    (bad : w.invalid i = true) (pending : unresolved (w.ledger i))
    (noRecovery : ∀ f ∈ fs, (f i).proposal ≠ .retire)
    (rs : List Row) (own : Nat → Bool) (absent : own i = false)
    (x : AtBoundary) (h : Represents rs x.receipt (execute w fs).ledger own)
    (orphan : x.orphan = rs.any Row.orphan)
    (c : Contract) (hc : c ∈ entries) (write : c.kind = .write) :
    observed c x = .blocked true ∧ expected c x = .blocked true := by
  have guard := conflictedBlocksDispatch w fs i bad pending noRecovery rs x.receipt own absent h
  have batch := List.all_eq_true.mp batchClass c hc
  simp [write] at batch
  obtain ⟨ro, io, _⟩ := ordinaryWrite c hc write
  rw [← decisionExact c hc]
  simp [observed, write, batch, ro, io, orphan, show (Kind.write == Kind.recovery) = false from rfl, guard]

#print axioms conflictToGate
end Runtime.Admission
