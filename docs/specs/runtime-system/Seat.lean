import Handoff

namespace Runtime.Seat
open Runtime.Data Runtime.Signals Runtime.Admission Runtime.Project

def BoundHandoff (name session app : String) (seat epoch owner : Nat)
    (p : Value) (rows : List Record) : Prop :=
  (name = "begin_hotseat_turn" ∨ name = "end_hotseat_turn") ∧
  0 < epoch ∧ 0 < owner ∧ seat ≤ 1 ∧
  p.field "epoch" = .integer epoch ∧ key p = .integer owner ∧ p.field "seat" = .integer seat ∧
  p.field "tool" = .text name ∧ p.field "session" = .text session ∧ p.field "phase" = .text "submitted" ∧
  ∃ r ∈ rows, r.id = owner ∧ r.epoch = epoch ∧ r.session = app ∧ r.tool = name

theorem ownerExact (name session app : String) (seat epoch owner : Nat) (p : Value) (rows : List Record) :
    matchesOwner name session app seat epoch owner p rows = true ↔
      BoundHandoff name session app seat epoch owner p rows := by
  have eq (v : Value) (n : Nat) (h : v.isInt = true) (e : v.number = (n : Int)) :
      v = .integer n := by
    cases v <;> simp_all [Value.isInt,Value.number]
  simp [matchesOwner,BoundHandoff,atLeast,textFieldExact,and_assoc]
  intro _
  constructor
  · rintro ⟨te,he,ee,ti,hi,ei,ts,_,hs,es,t,s,k,r,mem,id,tool,sess,e⟩
    exact ⟨by omega,by omega,by omega,eq _ _ te ee,eq _ _ ti ei,eq _ _ ts es,
      t,s,k,r,mem,id,e,sess,tool⟩
  · rintro ⟨he,hi,hs,ee,ei,es,t,s,k,r,mem,id,e,sess,tool⟩
    rw [ee,ei,es]
    refine ⟨rfl,?_,rfl,rfl,?_,rfl,rfl,?_,?_,rfl,t,s,k,r,mem,id,tool,sess,e⟩ <;>
      simp [Value.number] <;> omega

theorem liveRequiresEvidence (journal submitted observing : Bool) :
    refuse true journal submitted observing = false ↔ observing = true := by
  simp [refuse]

theorem neverResubmit (registered ok : Bool) : maySend registered true ok = false := by
  simp [maySend]

theorem handoffVisible (id : Nat) (others : List Bool) : hasPending (some id) others = true := by
  simp [hasPending,pythonHasPending]

theorem guideExact (id epoch : Nat) (app : String) (rows : List Record) :
    let found := rows.find? (fun r => r.id == id)
    let cmd := guidance id epoch app rows
    (cmd = "hotseat begin" ↔ ∃ r, found = some r ∧ r.session = app ∧ r.epoch = epoch ∧ r.tool = "begin_hotseat_turn") ∧
    (cmd = "hotseat end" ↔ ∃ r, found = some r ∧ r.session = app ∧ r.epoch = epoch ∧ r.tool = "end_hotseat_turn") := by
  cases h : rows.find? (fun r => r.id == id) <;> simp [guidance,h] <;> grind

-- Include every ordinary write. The two group entry points use the
-- stronger shared-file comparison, independently of the in-memory gate.
set_option maxRecDepth 4096 in
theorem handoffClass : entries.all (fun c => c.kind != .write || !(flags c.expected).handoff) = true := by
  decide +kernel

theorem handoffBarrier (c : Contract) (hc : c ∈ entries) (write : c.kind = .write)
    (s : Facts) (live : s.handoff = true) :
    pythonGate c.readOnly c.gameIO (flags c.allowed) s = true := by
  have denied := List.all_eq_true.mp handoffClass c hc
  simp [write] at denied
  obtain ⟨ro,io,_⟩ := ordinaryWrite c hc write
  rw [gateExact c hc]
  simp [barred,live,denied,ro,io]

end Runtime.Seat
