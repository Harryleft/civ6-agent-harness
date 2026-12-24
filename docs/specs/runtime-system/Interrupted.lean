import Delivery

namespace Runtime.Delivery
open Runtime.Effects Runtime.Journal

-- The BaseException handler in _invoke performs separate SQLite transactions.
-- If tracker.enter() has to run first, failure of .unknown cannot undo it.
inductive DiskResult where
  | removed
  | retained (row : Delivery.Row)
  | interrupted (row : Delivery.Row)
  deriving DecidableEq

def cleanup (t : Tracker) (audited counted : Bool) (r : Delivery.Row) (epoch : Nat)
    (enterOK finishOK : Bool) : DiskResult :=
  if cancelDiscard t.continued t.external t.entered audited t.failed counted t.sent then
    if remove r epoch t.entered && finishOK then .removed else .interrupted r
  else
    let before := if t.entered then some r
      else if enterOK then advance r epoch .recorded .submitting else none
    match before with
    | none => .interrupted r
    | some q =>
      match advance q epoch .submitting .unknown with
      | none => .interrupted q
      | some u => if finishOK then .retained u else .interrupted q

theorem cancellationDeletes (t : Tracker) (audited counted : Bool) (r : Delivery.Row)
    (epoch : Nat) (enterOK finishOK : Bool) :
    cleanup t audited counted r epoch enterOK finishOK = .removed ↔
      t.continued = false ∧ t.external = false ∧
      ((t.entered = false ∧ (audited ∨ t.failed)) ∨ (counted ∧ t.sent = false)) ∧
      r.batch = none ∧ r.epoch = epoch ∧
      (r.state = .recorded ∨ (r.state = .submitting ∧ t.entered)) ∧ finishOK := by
  unfold cleanup
  split
  · simp_all [cancellationExact,removeExact,and_assoc]
  · split
    · simp_all [cancellationExact] <;> grind
    · split <;> simp_all [cancellationExact] <;> grind

theorem cancellationRetains (t : Tracker) (audited counted : Bool) (r : Delivery.Row)
    (epoch : Nat) (enterOK finishOK : Bool) (live : r.batch = none)
    (owned : r.epoch = epoch) (stage : r.state = if t.entered then .submitting else .recorded)
    (keep : cancelDiscard t.continued t.external t.entered audited t.failed counted t.sent = false) :
    cleanup t audited counted r epoch enterOK finishOK =
      if !t.entered && !enterOK then .interrupted r
      else if finishOK then .retained {r with state := .unknown}
      else .interrupted {r with state := .submitting} := by
  simp only [cleanup,keep,Bool.false_eq_true,↓reduceIte]
  cases h : t.entered <;> cases enterOK <;> cases finishOK <;>
    simp [advance,live,owned,stage,h] <;> cases r <;> rename_i st _ _ _ _ _ _ _ _ _ _ <;> cases st <;> simp_all

theorem cutAfterSend (t : Tracker) (events : List Effects.Event) (r : Delivery.Row) (epoch : Nat)
    (live : r.batch = none) (owned : r.epoch = epoch) (entered : r.state = .submitting)
    (audited counted enterOK finishOK : Bool) :
    cleanup (events.foldl update (update t .write)) audited counted r epoch enterOK finishOK =
      if finishOK then .retained {r with state := .unknown} else .interrupted r := by
  have sticky (s : Tracker) (xs : List Effects.Event) (h : s.entered) : (xs.foldl update s).entered := by
    induction xs generalizing s with
    | nil => exact h
    | cons e es ih => exact ih _ (by cases e <;> simp [update,h])
  have active := sticky (update t .write) events rfl
  have safe := retainTrace (update t .write) events (by simp [protectedState,update]) audited counted
  rw [cancellationRetains _ _ _ _ _ _ _ live owned (by simp [active,entered]) safe]
  simp [active]
  cases r
  rename_i st _ _ _ _ _ _ _ _ _ _
  cases st
  simp_all

end Runtime.Delivery
