import AckRun

namespace Runtime.Settlement
open Runtime.Journal Runtime.Data

-- Binding a new controller is itself a durable transaction. Rejection of
-- a stale ACK must preserve delivery, even when a migration was committed.
structure Access where
  owner : Option Nat
  who : Nat
  fault : ClaimExit
  journal : Bool

def acquire (a : Access) (t : Tables) (m : Message) : Session × Bool :=
  let s : Session := ⟨t.disk,a.owner⟩
  if a.journal && (gate (req m)).isSome then claim s a.who a.fault else (s,false)

def acquired (a : Access) (t : Tables) (m : Message) : Tables :=
  let d := (acquire a t m).1.disk
  { t with
    disk := d
    witnessText := fun k => if t.disk.witness.contains k && !d.witness.contains k then none else t.witnessText k }

def runAck (a : Access) (t : Tables) (m : Message) : Tables × Reply :=
  let u := acquired a t m
  if (acquire a t m).2 then execute u m else (u,⟨false,false⟩)

theorem acquirePreserves (a : Access) (t : Tables) (m : Message) (unique : Unique t) :
    let u := acquired a t m
    Unique u ∧ u.disk.queue = t.disk.queue ∧ u.disk.payload = t.disk.payload ∧
      u.archive = t.archive ∧ u.disk.rows.map Stored.id = t.disk.rows.map Stored.id := by
  rcases unique with ⟨queue,rows,witness⟩
  have filtered := witness.sublist (List.filter_sublist
    (p := fun k => t.disk.rows.any fun r => r.id == k))
  simp only [acquired,acquire,Unique]
  split
  · cases h : a.owner with
    | some n => simp [lockedExact,queue,rows,witness]
    | none =>
      rw [(claimExact ..).2.1]
      split
      · simp [queue,rows,witness]
      · simp only [migrationExact,queue,rows,true_and]
        exact ⟨filtered,trivial⟩
  · simp [queue,rows,witness]

def Admitted (a : Access) (t : Tables) (m : Message) (n : Nat) : Prop :=
  (acquire a t m).2 ∧ Permit (acquired a t m) m n

theorem controllerAck (a : Access) (t : Tables) (m : Message) (unique : Unique t) :
    (∀ n, Admitted a t m n →
      runAck a t m = (target (acquired a t m) n,⟨true,m.finish == .returned⟩)) ∧
    ((¬ ∃ n, Admitted a t m n) → runAck a t m = (acquired a t m,⟨false,false⟩)) := by
  have h := rawSettlement (acquired a t m) m (acquirePreserves a t m unique).1
  cases ok : (acquire a t m).2 <;> simp [Admitted,runAck,ok]
  simpa using h

theorem ackReleasesIff (a : Access) (t : Tables) (m : Message) (unique : Unique t) :
    ((runAck a t m).1.disk.queue ≠ t.disk.queue ↔ ∃ n, Admitted a t m n) ∧
    ((runAck a t m).2.confirmed ↔ (∃ n, Admitted a t m n) ∧ m.finish = .returned) := by
  have result := controllerAck a t m unique
  have queue := (acquirePreserves a t m unique).2.1
  by_cases ok : ∃ n, Admitted a t m n
  · obtain ⟨n,allow⟩ := ok
    have present := allow.2.1.1
    rw [queue] at present
    have change : t.disk.queue.tail ≠ t.disk.queue := by
      cases e : t.disk.queue with
      | nil => simp [e] at present
      | cons x xs => simp
    have existsOk : ∃ n, Admitted a t m n := ⟨n,allow⟩
    simp [result.1 n allow,target,queue,change,existsOk]
  · simp [result.2 ok,queue,ok]

-- Includes wrong ids, failed SDK re-parsing, ill-typed values and empty queues.
theorem onlyCurrentRaw (a : Access) (t : Tables) (m : Message) (unique : Unique t)
    (bad : ¬ ∃ n, t.disk.queue.head? = some n ∧ RequestFor m n) :
    (runAck a t m).1.disk.queue = t.disk.queue ∧
    (runAck a t m).1.disk.payload = t.disk.payload ∧
    (runAck a t m).1.archive = t.archive ∧ (runAck a t m).2 = ⟨false,false⟩ := by
  have keep := acquirePreserves a t m unique
  have no : ¬ ∃ n, Admitted a t m n := by
    rintro ⟨n,_,⟨head,request,_⟩,_⟩
    exact bad ⟨n,keep.2.1 ▸ head,request⟩
  rw [(controllerAck a t m unique).2 no]
  exact ⟨keep.2.1,keep.2.2.1,keep.2.2.2.1,rfl⟩

end Runtime.Settlement
