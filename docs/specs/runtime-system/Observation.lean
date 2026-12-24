import Delivery
import ChoiceText

namespace Runtime.Observation
open Runtime.Choices Runtime.Government Runtime.Delivery Runtime.Data

-- Polling input ends on cancellation, a terminal read failure or timeout.
-- Incomplete observations can be retried. Scope conflicts permanently
-- invalidate the current pending action, even when later reads look good.
inductive Read (α : Type) where
  | missing
  | conflict
  | sample (value : α)

def poll (check : α → Option β) : List (Read α) → Option β
  | [] => none
  | .conflict :: _ => none
  | .missing :: rs => poll check rs
  | .sample x :: rs => (check x).orElse (fun _ => poll check rs)

def Retry (check : α → Option β) : Read α → Prop
  | .missing => True
  | .conflict => False
  | .sample v => check v = none

theorem firstEvidence (check : α → Option β) (rs : List (Read α)) (v : β) :
    poll check rs = some v ↔ ∃ before x later, rs = before ++ .sample x :: later ∧
      (∀ r ∈ before, Retry check r) ∧ check x = some v := by
  constructor
  · induction rs with
    | nil => simp [poll]
    | cons r rs ih =>
      have next (ok : Retry check r) (tail : poll check rs = some v) :
          ∃ before x later, r :: rs = before ++ .sample x :: later ∧
            (∀ u ∈ before, Retry check u) ∧ check x = some v := by
        obtain ⟨pre,x,post,eq,all,last⟩ := ih tail
        exact ⟨r :: pre,x,post,by simp [eq],by simpa [ok] using all,last⟩
      cases r with
      | conflict => simp [poll]
      | missing => exact next trivial
      | sample x =>
        cases h : check x with
        | none => simpa [poll,h] using next h
        | some y =>
          intro accepted
          have eq : y = v := by simpa [poll,h] using accepted
          exact ⟨[],x,rs,rfl,by simp,eq ▸ h⟩
  · rintro ⟨before,x,later,rfl,all,ok⟩
    induction before with
    | nil => simp [poll,ok]
    | cons r rs ih =>
      have step := all r (by simp)
      have tail := ih (fun u mem => all u (by simp [mem]))
      cases r with
      | conflict => contradiction
      | missing => exact tail
      | sample u =>
        change check u = none at step
        simp [poll,step,tail]

theorem evidenceStable (check : α → Option β) (rs later : List (Read α)) (v : β)
    (accepted : poll check rs = some v) :
    poll check (rs ++ later) = some v := by
  obtain ⟨pre,x,post,rfl,prior,ok⟩ := (firstEvidence ..).mp accepted
  exact (firstEvidence ..).mpr ⟨pre,x,post ++ later,by simp,prior,ok⟩

structure Reading where
  ticket : Ticket
  busy : Option Bool
  facts : Facts

def check (a : Choices.Input) (i : Intent) (r : Reading) :=
  governmentOutcome a i r.ticket r.busy r.facts

def EffectiveAt (a : Choices.Input) (i : Intent) (r : Reading) : Prop :=
  let x := r.facts
  Requested a i.target ∧ i.operation = "change_government" ∧ Matches i r.ticket r.busy ∧
    x.request = i.target ∧ x.noop = r.ticket.noop ∧ BoundTarget x ∧
    x.current = x.index ∧ x.name = i.target ∧ x.first = some false ∧ Considered x

theorem observedGovernment (a : Choices.Input) (i : Intent) (rs : List (Read Reading)) :
    poll (check a i) rs = some "confirmed" ↔
      ∃ before r later, rs = before ++ .sample r :: later ∧
        (∀ u ∈ before, Retry (check a i) u) ∧ EffectiveAt a i r := by
  rw [firstEvidence]
  simp only [check,requestedGovernmentEffective,EffectiveAt]

theorem startedNeverPromoted (a : Choices.Input) (i : Intent) (rs later : List (Read Reading))
    (began : poll (check a i) rs = some "started") :
    poll (check a i) (rs ++ later) ≠ some "confirmed" := by
  rw [evidenceStable _ _ _ _ began]
  decide

-- ResultText and SQLite copy this status. The other fields are retained
-- verbatim as parameters here; no correctness of their values is inferred.
def finalize (call : Delivery.Call) (phase : String) (fields : List (String × Value)) :=
  { call with outcome := some (.object (("status",.text phase) :: fields)) }

theorem recordedPhase (a : Choices.Input) (i : Intent) (rs : List (Read Reading))
    (call : Delivery.Call) (fields : List (String × Value)) (d : DB) (phase : String)
    (polled : poll (check a i) rs = some phase)
    (commit : (transaction (finalize call phase fields) d).2 = true) :
    ∃ stored outcome, (transaction (finalize call phase fields) d).1.delivery call.batch.key = some stored ∧
      stored.outcome = some outcome ∧ outcome.field "status" = .text phase ∧
      (phase = "confirmed" ↔ ∃ before r later, rs = before ++ .sample r :: later ∧
        (∀ u ∈ before, Retry (check a i) u) ∧ EffectiveAt a i r) := by
  let f := finalize call phase fields
  have yes : transaction f d = ((transaction f d).1,true) := by rw [← commit]
  obtain ⟨after,_,eq⟩ := ((deliveryAtomic f d).1 _).mp yes
  refine ⟨receipt f d, .object (("status",.text phase) :: fields),?_,rfl,rfl,?_⟩
  · change (transaction f d).1.delivery f.batch.key = _
    rw [eq]
    simp [store,receipt]
  · rw [← observedGovernment,polled,Option.some.injEq]

-- A fresh Lua witness is populated before RequestChangeGovernment. If a
-- request or acknowledgement throws, its return marker remains unset.
structure Native where
  prepare : Setup
  returned : Bool
  accepted : Bool
  acknowledgeReturned : Bool

def link (n : Native) (idx hash : Int) (noop : Bool) (r : Reading) : Reading :=
  let called := noop || n.returned
  { r with
    ticket := { r.ticket with noop := noop, entered := !noop, returned := !noop && n.returned }
    facts := { r.facts with
      request := r.ticket.target
      target := idx
      submittedHash := hash
      turn := n.prepare.turn.getD 0
      duration := n.prepare.duration.getD 0
      prior := n.prepare.previousEnd.getD 0
      noop := noop
      accepted := !noop && n.accepted
      entered := called
      returned := called && n.acknowledgeReturned } }

def fresh (a : Choices.Input) (i : Intent) (n : Native) (rs : List (Read Reading)) :=
  match preflight n.prepare i.target with
  | none => none
  | some (idx,hash,noop) => poll (fun r => check a i (link n idx hash noop r)) rs

def Successful (a : Choices.Input) (i : Intent) (n : Native) (rs : List (Read Reading)) :=
  ∃ idx hash noop, Eligible n.prepare i.target idx hash noop ∧
    ∃ before r later, rs = before ++ .sample r :: later ∧
      (∀ u ∈ before, Retry (fun v => check a i (link n idx hash noop v)) u) ∧
      EffectiveAt a i (link n idx hash noop r)

theorem freshEffect (a : Choices.Input) (i : Intent) (n : Native) (rs : List (Read Reading)) :
    fresh a i n rs = some "confirmed" ↔ Successful a i n rs := by
  simp only [fresh,Successful,← governmentPreflight]
  cases h : preflight n.prepare i.target with
  | none => simp
  | some p =>
    obtain ⟨idx,hash,noop⟩ := p
    simp only [firstEvidence,check,requestedGovernmentEffective,EffectiveAt]
    constructor
    · intro ok
      exact ⟨idx,hash,noop,rfl,ok⟩
    · rintro ⟨_,_,_,eq,ok⟩
      cases eq
      exact ok

theorem freshCalls (a : Choices.Input) (i : Intent) (n : Native) (rs : List (Read Reading))
    (yes : fresh a i n rs = some "confirmed") :
    Requested a i.target ∧ n.acknowledgeReturned ∧
      ∃ idx hash, n.prepare.index = some idx ∧ n.prepare.hash = some hash ∧
        ((n.prepare.current = some idx ∧ effects n.prepare i.target false n.returned = [.consider]) ∨
         (n.prepare.current ≠ some idx ∧ n.returned ∧
          effects n.prepare i.target false n.returned = [.change hash,.consider])) := by
  obtain ⟨idx,hash,noop,ready,_,r,_,_,_,effect⟩ := (freshEffect ..).mp yes
  have lookup := (governmentPreflight ..).mpr ready
  obtain ⟨_,_,index,key,_,_,_,_,_,cur,prior,mode⟩ := ready
  have considered := effect.2.2.2.2.2.2.2.2.2
  simp [link,Considered] at considered
  refine ⟨effect.1,by grind,idx,hash,index,key,?_⟩
  simp [effects,lookup,prior]
  grind

end Runtime.Observation
