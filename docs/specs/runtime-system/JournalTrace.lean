import Journal

namespace Runtime.Journal
open Runtime.Data Runtime.Ingress Runtime.Effects

-- A read snapshot may differ arbitrarily at each call. Only the actual
-- queue is threaded. No consistency of the other columns is presumed
-- between snapshots. Only the ACK branch consults the supplied request.
structure Observation where
  operation : Boundary
  snapshot : Session
  request : Request

def Observation.session (o : Observation) (q : List Nat) : Session :=
  { o.snapshot with disk := {o.snapshot.disk with queue := q} }

def Observation.bind (o : Observation) (q : List Nat) : Boundary :=
  Invocation.bind ⟨o.operation,attempt (o.session q) o.request⟩ q

def evaluate (q : List Nat) : List Observation → List Boundary
  | [] => []
  | o :: os => o.bind q :: evaluate ((o.bind q).transition q) os

def finalQueue (q : List Nat) (os : List Observation) := (Effects.replay q (evaluate q os)).2

theorem dynamicTrace (q : List Nat) (os : List Observation)
    (unique : q.Nodup) (sorted : q.Pairwise (· < ·)) :
    Effects.replay q (evaluate q os) = Effects.policy q (evaluate q os) ∧
      (finalQueue q os).Nodup ∧ (finalQueue q os).Pairwise (· < ·) :=
  ⟨(receiptTrace q _ unique).1,(receiptTrace q _ unique).2,traceOrdered q _ sorted⟩

-- The outgoing queue is computed by SQL filtering, followed by all
-- arrivals, even when a new lower receipt id can preempt the old head.
theorem lossAtStep (q : List Nat) (o : Observation) (id : Nat) (unique : q.Nodup)
    (present : id ∈ q) (lost : id ∉ (o.bind q).transition q) :
    o.operation.contract.val.kind = .ack ∧ ∃ v, Evidence (o.session q) o.request id v := by
  unfold Boundary.transition at lost
  split at lost
  · rename_i ack
    refine ⟨by simpa [Observation.bind,Invocation.bind] using ack,?_⟩
    let c := attempt (o.session q) o.request
    have gone : id ∉ (perform q c false none).remaining := fun h => lost (arrivalsKeep _ _ id h)
    have step := ackFromValues _ c unique false none
    by_cases auth : Authorized q c
    · obtain ⟨n,v,ev⟩ := commitNeeds (o.session q) o.request auth
      rw [(step.2.1 auth).1] at gone
      have head : q.head? = some n := ev.1
      have eq : n = id := by
        cases q <;> simp_all only [List.head?_cons, List.mem_cons, List.tail_cons, List.not_mem_nil,
          Option.some.injEq] <;> grind
      exact ⟨v,eq ▸ ev⟩
    · rw [(step.2.2 auth).1] at gone
      exact (gone present).elim
  · exact (lost (arrivalsKeep _ _ id present)).elim

-- The witness locates a real trace position, with the queue obtained by
-- running its exact prefix. A merely possible ACK in an unrelated state
-- is not sufficient.
theorem lossWitness (q : List Nat) (os : List Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q) (lost : id ∉ finalQueue q os) :
    ∃ before o after v, os = before ++ o :: after ∧ o.operation.contract.val.kind = .ack ∧
      Evidence (o.session (finalQueue q before)) o.request id v := by
  induction os generalizing q with
  | nil => exact (lost present).elim
  | cons o os ih =>
    by_cases remains : id ∈ (o.bind q).transition q
    · obtain ⟨before,u,after,v,rfl,ack,ev⟩ :=
        ih _ (nextReceipt (o.bind q) q unique).2 remains lost
      exact ⟨o :: before,u,after,v,rfl,ack,ev⟩
    · obtain ⟨ack,v,ev⟩ := lossAtStep q o id unique present remains
      exact ⟨[],o,os,v,rfl,ack,ev⟩

theorem wrongIdPreserves (q : List Nat) (os : List Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q)
    (wrong : ∀ o ∈ os, o.operation.contract.val.kind = .ack →
      ∀ frame, o.request.line = some frame → Everywhere frame → route o.request frame = true →
        argument frame ≠ .integer id ∨ o.request.finish = .abort) :
    id ∈ finalQueue q os := by
  by_cases remains : id ∈ finalQueue q os
  · exact remains
  obtain ⟨before,o,after,v,rfl,ack,ev⟩ := lossWitness q os id unique present remains
  obtain ⟨_,_,_,_,_,_,done,_,frame,line,clean,ok,arg⟩ := ev
  exact ((wrong o (by simp) ack frame line clean ok).elim (fun h => h arg) done).elim

theorem replayBarrier (q : List Nat) (os : List Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q)
    (wrong : ∀ o ∈ os, o.operation.contract.val.kind = .ack →
      ∀ frame, o.request.line = some frame → Everywhere frame → route o.request frame = true →
        argument frame ≠ .integer id ∨ o.request.finish = .abort)
    (next : Boundary) (write : next.contract.val.kind = .write) :
    Admission.observed next.contract.val (next.input (finalQueue q os)) = .blocked true :=
  unacknowledgedBlocks _ [] id (wrongIdPreserves q os id unique present wrong)
    (by simp) next write

-- Evidence is about the actual prefix state and the original decoded
-- argument object, before any validation, defaulting or SDK conversions.
theorem onlyOriginalAck (q : List Nat) (os : List Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q) (lost : id ∉ finalQueue q os) :
    ∃ before o after v frame, os = before ++ o :: after ∧ o.operation.contract.val.kind = .ack ∧
      Evidence (o.session (finalQueue q before)) o.request id v ∧
      o.request.line = some frame ∧ Everywhere frame ∧
      (frame.field "params").field "arguments" = .object [("receipt_id",.integer id)] ∧
      1 ≤ (id : Int) ∧ (id : Int) ≤ 9223372036854775807 := by
  obtain ⟨before,o,after,v,split,ack,ev⟩ := lossWitness q os id unique present lost
  have raw := ev
  obtain ⟨_,_,_,_,_,_,_,_,frame,line,clean,ok,arg⟩ := raw
  exact ⟨before,o,after,v,frame,split,ack,ev,line,clean,originalId _ _ _ ok arg⟩

theorem malformedBarrier (q : List Nat) (os : List Observation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q)
    (bad : ∀ o ∈ os, o.operation.contract.val.kind = .ack →
      ∀ frame, o.request.line = some frame → Everywhere frame →
        (frame.field "params").field "arguments" ≠ .object [("receipt_id",.integer id)] ∨
          o.request.finish = .abort)
    (next : Boundary) (write : next.contract.val.kind = .write) :
    id ∈ finalQueue q os ∧
      Admission.observed next.contract.val (next.input (finalQueue q os)) = .blocked true := by
  have keep : id ∈ finalQueue q os := by
    by_cases kept : id ∈ finalQueue q os
    · exact kept
    obtain ⟨before,o,after,_,frame,rfl,ack,ev,line,clean,eq,_⟩ :=
      onlyOriginalAck q os id unique present kept
    obtain ⟨_,_,_,_,_,_,done,_⟩ := ev
    exact ((bad o (by simp) ack frame line clean).elim (fun h => h eq) done).elim
  exact ⟨keep,unacknowledgedBlocks _ [] id keep (by simp) next write⟩

#print axioms dynamicTrace
#print axioms lossAtStep
#print axioms lossWitness
#print axioms wrongIdPreserves
#print axioms replayBarrier
end Runtime.Journal
