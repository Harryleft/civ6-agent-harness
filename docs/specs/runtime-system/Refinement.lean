import Extracted

namespace Runtime

-- Database model at the ACK boundary: zero or one valid delivery, its
-- unique primary key matches its body. The lease serializes the transaction.
-- SQL NULL retired_by is not a match in a WHERE clause.
theorem ackExact (positive present equalId : Bool) :
    pythonAckReject positive present equalId = false ↔
      positive = true ∧ present = true ∧ equalId = true := by
  cases positive <;> cases present <;> cases equalId <;> decide

theorem cleanupExact (settled sameBatch : Bool) :
    sqlCleanup settled sameBatch = (settled && sameBatch, settled && sameBatch) := by
  cases settled <;> cases sameBatch <;> decide

-- For each key in the pending table, the native witness and pending
-- record have the same deletion predicate. An active row cannot be deleted.
def deletePair (accepted settled : Bool) (batch : Option Nat) (id : Nat) :=
  if accepted then sqlCleanup settled (batch == some id) else (false, false)

theorem activeSurvives (accepted settled : Bool) (id : Nat) :
    deletePair accepted settled none id = (false, false) := by
  cases accepted <;> cases settled <;> rfl

def remaining (receipt : Option Nat) (id : Nat) (valid : Bool) : Option Nat :=
  if pythonAckReject valid receipt.isSome (receipt == some id) then receipt else none

theorem remainingExact (receipt : Option Nat) (id : Nat) (valid : Bool) :
    remaining receipt id valid = if valid && receipt == some id then none else receipt := by
  cases receipt with
  | none => cases valid <;> rfl
  | some n =>
    unfold remaining
    cases valid <;> cases h : (some n == some id) <;> rfl

theorem wrongAcks (current : Nat) (xs : List (Nat × Bool))
    (wrong : ∀ x ∈ xs, x.1 ≠ current ∨ x.2 = false) :
    xs.foldl (fun receipt x => remaining receipt x.1 x.2) (some current) = some current := by
  induction xs with
  | nil => rfl
  | cons x xs ih =>
    rw [List.foldl_cons, remainingExact]
    have stay : (x.2 && some current == some x.1) = false := by
      rcases wrong x (by simp) with h | h
      · simp [Ne.symm h]
      · simp [h]
    rw [stay]
    exact ih (fun y hy => wrong y (by simp [hy]))

#print axioms ackExact
#print axioms cleanupExact
#print axioms activeSurvives
#print axioms remainingExact
#print axioms wrongAcks

-- The verified projection of the ACK endpoint consists of the delivered
-- receipt, the two deletion decisions per pending key, and any success reply.
-- claim preserves delivery. The DB is held under the exclusive lease and has
-- zero or one delivery with matching primary key. Atomic failure or cancellation
-- before commit leaves its original contents. After commit a reply may be lost.
theorem reportExact (ok : Bool) : pythonAckReport ok = ok := by
  cases ok <;> rfl

inductive EndAck where
  | abort     -- no journal, failed claim/read, DB rollback or cancellation
  | lost      -- transaction returned, no successful reply reached the caller
  | returned  -- the normal branch reached the caller
  deriving DecidableEq

structure Attempt where
  id : Nat
  valid : Bool
  finish : EndAck

def Attempt.durable (a : Attempt) : Bool := a.valid && a.finish != .abort

structure AckEffect where
  delivery : Option Nat
  erase : Bool × Bool
  reported : Option Nat

def endpoint (receipt : Option Nat) (a : Attempt) (settled : Bool) (batch : Option Nat) : AckEffect :=
  if a.finish == .abort then ⟨receipt, (false,false), none⟩ else
  let ok := !pythonAckReject a.valid receipt.isSome (receipt == some a.id)
  ⟨if ok then none else receipt, deletePair ok settled batch a.id,
   if a.finish == .returned && pythonAckReport ok then some a.id else none⟩

-- Independent postcondition. A lost reply need not imply rollback.
theorem transactionExact (receipt : Option Nat) (a : Attempt) (settled : Bool) (batch : Option Nat) :
    let accept := a.durable && receipt == some a.id
    let remove := accept && settled && batch == some a.id
    endpoint receipt a settled batch =
      ⟨if accept then none else receipt, (remove,remove),
       if accept && a.finish == .returned then some a.id else none⟩ := by
  rcases a with ⟨id,v,f⟩
  cases receipt <;> cases v <;> cases f <;>
    simp [Attempt.durable, endpoint, pythonAckReject, deletePair, cleanupExact, reportExact] <;>
    split <;> simp_all <;> rfl

theorem lostReplyRetry (id : Nat) (settled : Bool) (batch : Option Nat) :
    let first := endpoint (some id) ⟨id,true,.lost⟩ settled batch
    first.delivery = none ∧ first.reported = none ∧
      endpoint first.delivery ⟨id,true,.returned⟩ settled batch =
        ⟨none, (false,false), none⟩ := by
  simp [transactionExact, Attempt.durable]

def endpointTrace (receipt : Option Nat) (xs : List Attempt) :=
  xs.foldl (fun r x => (endpoint r x false none).delivery) receipt

theorem traceExact (receipt : Option Nat) (xs : List Attempt) :
    endpointTrace receipt xs =
      (xs.map (fun a => (a.id,a.durable))).foldl (fun r x => remaining r x.1 x.2) receipt := by
  induction xs generalizing receipt with
  | nil => rfl
  | cons x xs ih =>
    change endpointTrace (endpoint receipt x false none).delivery xs = _
    rw [ih, transactionExact, List.map_cons, List.foldl_cons, remainingExact]

#print axioms reportExact
#print axioms transactionExact
#print axioms lostReplyRetry
#print axioms traceExact

structure Row where
  state : RowState
  old : Bool
  live : Bool
  batch : Bool

-- A live child owns one native call. It cannot discharge the enclosing
-- batch at the next dispatch, including after a late confirmation.
def Row.owned (r : Row) := r.live && !r.batch

def Row.phase (r : Row) : Phase := if r.old then .detached else .unknown
def Row.orphan (r : Row) := pythonOrphan r.state r.old r.live r.batch

-- Dispatch boundary: only the projection of open rows and the delivery
-- indicator are used. No size bound, ordering or uniqueness assumption.
structure Represents (rs : List Row) (receipt : Bool) (s : Ledger) (own : Nat → Bool) : Prop where
  delivery : receipt = true ↔ ∃ i, s i = .delivered
  sound : ∀ r ∈ rs, ∃ i, s i = r.phase ∧ own i = r.owned
  complete : ∀ i, s i = .unknown ∨ s i = .detached →
    ∃ r ∈ rs, s i = r.phase ∧ own i = r.owned

theorem rowExact (r : Row) :
    (¬ r.orphan = true) ↔ r.phase ≠ .detached ∧ (r.phase = .unknown → r.owned = true) := by
  rcases r with ⟨st, old, live, batch⟩
  cases st <;> cases old <;> cases live <;> cases batch <;> decide

theorem dispatchExact (rs : List Row) (receipt recovery : Bool) (s : Ledger) (own : Nat → Bool)
    (h : Represents rs receipt s own) :
    pythonReject false receipt (rs.any Row.orphan) recovery = false ↔ admits s own recovery := by
  have gate : ∀ a b c, pythonReject false a b c = false ↔
      ¬ (a = true) ∧ (c = true ∨ b = false) := by decide
  rw [gate, h.delivery, List.any_eq_false]
  constructor
  · rintro ⟨none, ok⟩ i
    refine ⟨fun e => none ⟨i, e⟩, ?_⟩
    rcases ok with yes | clean
    · exact Or.inl yes
    right
    by_cases u : s i = .unknown ∨ s i = .detached
    · obtain ⟨r, hr, a, b⟩ := h.complete i u
      rw [a, b]
      exact (rowExact r).mp (clean r hr)
    · exact ⟨fun e => u (.inr e), fun e => False.elim (u (.inl e))⟩
  · intro ok
    refine ⟨fun ⟨i,e⟩ => (ok i).1 e, ?_⟩
    by_cases yes : recovery = true
    · exact Or.inl yes
    right
    intro r hr
    obtain ⟨i, a, b⟩ := h.sound r hr
    apply (rowExact r).mpr
    rw [← a, ← b]
    exact (ok i).2.resolve_left yes

-- Compose the source guard with the unbounded delivery theorem.
theorem pythonBlocksUntilAck (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : s i = .delivered) (he : ∀ b ∈ bs, b i ≠ .ack)
    (rs : List Row) (receipt recovery : Bool) (own : Nat → Bool)
    (h : Represents rs receipt (run s bs) own) :
    pythonReject false receipt (rs.any Row.orphan) recovery = true := by
  apply (show ∀ a : Bool, (a = false → False) → a = true by decide)
  exact fun pass =>
    deliveryBlocksAll s i bs hp he own recovery ((dispatchExact _ _ _ _ _ h).mp pass)

-- Independent specification for the finite observation alphabet.
structure Sample where
  mode : Mode
  civ : Fact
  seed : Fact
  turn : Turn
  player : Fact

def Sample.conflict (x : Sample) : Bool :=
  x.civ == .other || x.seed == .other || x.player == .other || x.turn == .other ||
    (x.turn == .next && x.mode != .advance)

def Sample.complete (x : Sample) : Bool :=
  x.civ != .missing && x.seed != .missing && x.player != .missing && x.turn != .missing

def sampleStep (bad : Bool) (x : Sample) :=
  observed x.mode bad x.civ x.seed x.turn x.player

set_option maxHeartbeats 3000000 in
theorem scopeExact (bad : Bool) (x : Sample) :
    sampleStep bad x = (bad || x.conflict, x.complete && !(bad || x.conflict)) := by
  rcases x with ⟨m,c,s,t,p⟩
  cases m <;> cases bad <;> cases c <;> cases s <;> cases t <;> cases p <;> rfl

-- A handoff copies the invalid bit. This assumes the transaction committed.
inductive Input where
  | observe (x : Sample)
  | restart

def transduce (bad : Bool) : List Input → List Bool
  | [] => []
  | .restart :: xs => transduce bad xs
  | .observe x :: xs => (sampleStep bad x).2 :: transduce (sampleStep bad x).1 xs

def policy (bad : Bool) : List Input → List Bool
  | [] => []
  | .restart :: xs => policy bad xs
  | .observe x :: xs =>
    (x.complete && !(bad || x.conflict)) :: policy (bad || x.conflict) xs

theorem allPrefixes (bad : Bool) (xs : List Input) : transduce bad xs = policy bad xs := by
  induction xs generalizing bad with
  | nil => rfl
  | cons x xs ih => cases x <;> simp [transduce, policy, scopeExact, ih]

theorem noRevival (xs : List Input) : true ∉ transduce true xs := by
  induction xs with
  | nil => simp [transduce]
  | cons x xs ih => cases x <;> simp [transduce, scopeExact, ih]

theorem contradictionBlocksSuffix (bad : Bool) (x : Sample) (xs : List Input)
    (conflict : x.conflict = true) : true ∉ transduce bad (.observe x :: xs) := by
  simp [transduce, scopeExact, conflict, noRevival]

-- A CLI probe is an input, whereas Event.probe already encodes success.
-- No deterministic function on the old projection can reproduce both traces.
theorem noPhaseOnlyProbe :
    ¬ ∃ f : Phase → Nat → Phase, ∀ r ∈ replay, f r.1 r.2.1 = r.2.2.2 := by
  rintro ⟨f, h⟩
  have a : f .detached 1 = .detached := h (.detached, 1, true, .detached) (by decide)
  have b : f .detached 1 = .delivered := h (.detached, 1, false, .delivered) (by decide)
  exact Phase.noConfusion (a.symm.trans b)

theorem replayWithInvalidBit :
    ∀ r ∈ replay, step r.1 (if r.2.2.1 then .idle else .probe) = r.2.2.2 := by
  simp [replay, step]

-- Even the bit is insufficient for a command-level semantics if the
-- native busy state is hidden from the observer.
theorem noBitOnlyProbe :
    ¬ ∃ f : Phase → Nat → Bool → Phase, ∀ r ∈ busyReplay, f r.1 r.2.1 r.2.2.1 = r.2.2.2 := by
  rintro ⟨f, h⟩
  have a : f .detached 1 false = .detached := h (.detached, 1, false, .detached) (by decide)
  have b : f .detached 1 false = .delivered := h (.detached, 1, false, .delivered) (by decide)
  exact Phase.noConfusion (a.symm.trans b)

#print axioms noBitOnlyProbe

-- The unguarded product also permits an extra trace: a second request
-- can be recorded while the first is awaiting delivery.
theorem rawProductOverapproximates :
    ∃ s : Ledger, (∀ own, ¬ admits s own false) ∧
      advance s (fun i => if i = 1 then .record else .idle) 1 = .recorded ∧
      ∃ xs, s = run (fun _ => .fresh) xs := by
  let xs : List Batch := [fun i => if i = 0 then .record else .idle,
                          fun i => if i = 0 then .enter else .idle,
                          fun i => if i = 0 then .settle else .idle]
  exact ⟨run (fun _ => .fresh) xs, fun _ h => (h 0).1 rfl, rfl, xs, rfl⟩

-- Source-derived one-field control flow. The hypothesis for each pair
-- of parsers/runtimes is represented explicitly by the shared Booleans.
theorem fieldAgreement (known bad ok valid eqv alt : Bool) :
    luaField known bad ok valid eqv alt = pythonField known bad (ok && valid) (eqv || alt) := by
  cases known <;> cases bad <;> cases ok <;> cases valid <;> cases eqv <;> cases alt <;> rfl

theorem probeGuardExact (d b checking valid id : Bool) :
    pythonWitness d b checking valid id = true ↔ d = true ∧ b = false ∧ checking = false ∧ valid = true ∧ id = true := by
  cases d <;> cases b <;> cases checking <;> cases valid <;> cases id <;> decide

-- Refine the ledger with one durable invalid bit per key. A proposed
-- settle/probe already requires positive domain evidence. The bit can
-- veto it. Retirement denotes separately verified recovery.
structure World where
  ledger : Ledger
  invalid : Nat → Bool

structure Packet where
  proposal : Event
  observedScope : Option Sample
  witness : Bool
  inFlight : Bool
  validId : Bool
  sameId : Bool

abbrev Frame := Nat → Packet

def latch (prior : Bool) (p : Packet) : Bool :=
  match p.observedScope with
  | none => prior
  | some x => (sampleStep prior x).1

def scopeOK (prior : Bool) (p : Packet) : Bool :=
  match p.observedScope with
  | none => !prior
  | some x => (sampleStep prior x).2

def classify (prior : Bool) (p : Packet) : Event :=
  match p.proposal with
  | .probe => if pythonWitness p.witness (latch prior p) p.inFlight p.validId p.sameId && scopeOK prior p
              then .probe else .idle
  | .settle => if scopeOK prior p then .settle else .idle
  | e => e

def project (w : World) (f : Frame) : Batch := fun i => classify (w.invalid i) (f i)

def tick (w : World) (f : Frame) : World :=
  ⟨fun i => step (w.ledger i) (classify (w.invalid i) (f i)),
   fun i => latch (w.invalid i) (f i)⟩

def execute (w : World) : List Frame → World
  | [] => w
  | f :: fs => execute (tick w f) fs

def trace (w : World) : List Frame → List Batch
  | [] => []
  | f :: fs => project w f :: trace (tick w f) fs

theorem forwardSimulation (w : World) (fs : List Frame) :
    (execute w fs).ledger = run w.ledger (trace w fs) := by
  induction fs generalizing w with
  | nil => rfl
  | cons f fs ih => exact ih (tick w f)

theorem refinedAtMostOnce (w : World) (fs : List Frame) (i : Nat) :
    enters w.ledger i (trace w fs) + credit ((execute w fs).ledger i) ≤ credit (w.ledger i) := by
  rw [forwardSimulation]
  exact atMostOnce _ _ _

private theorem sticky (p : Packet) :
    latch true p = true ∧ scopeOK true p = false := by
  cases h : p.observedScope <;> simp [latch, scopeOK, h, scopeExact]

private theorem veto (p : Packet) (h : p.proposal ≠ .retire) :
    resolves (classify true p) = false := by
  cases e : p.proposal <;> simp_all [classify, resolves, (sticky p).2]

theorem vetoTrace (w : World) (fs : List Frame) (i : Nat)
    (bad : w.invalid i = true) (noRecovery : ∀ f ∈ fs, (f i).proposal ≠ .retire) :
    ∀ b ∈ trace w fs, resolves (b i) = false := by
  induction fs generalizing w with
  | nil => simp [trace]
  | cons f fs ih =>
    have still : (tick w f).invalid i = true := by simp [tick, bad, (sticky (f i)).1]
    intro b hb
    rcases List.mem_cons.mp hb with rfl | tail
    · simpa [project, bad] using veto (f i) (noRecovery f (by simp))
    · exact ih _ still (fun g hg => noRecovery g (by simp [hg])) b tail

-- Arbitrary interleavings on all other IDs, repeated crashes, ordinary
-- ACKs and fresh successful reads cannot release a conflicted orphan.
theorem conflictedBlocksDispatch (w : World) (fs : List Frame) (i : Nat)
    (bad : w.invalid i = true) (pending : unresolved (w.ledger i))
    (noRecovery : ∀ f ∈ fs, (f i).proposal ≠ .retire)
    (rs : List Row) (receipt : Bool) (own : Nat → Bool) (absent : own i = false)
    (h : Represents rs receipt (execute w fs).ledger own) :
    pythonReject false receipt (rs.any Row.orphan) false = true := by
  rw [forwardSimulation] at h
  apply (show ∀ a : Bool, (a = false → False) → a = true by decide)
  exact fun pass => orphanBlocksOrdinary w.ledger i _ pending
    (vetoTrace w fs i bad noRecovery) own absent ((dispatchExact _ _ _ _ _ h).mp pass)

#print axioms fieldAgreement
#print axioms probeGuardExact
#print axioms forwardSimulation
#print axioms refinedAtMostOnce
#print axioms conflictedBlocksDispatch
#print axioms dispatchExact
#print axioms pythonBlocksUntilAck
#print axioms scopeExact
#print axioms allPrefixes
#print axioms contradictionBlocksSuffix
#print axioms noPhaseOnlyProbe
#print axioms replayWithInvalidBit
#print axioms rawProductOverapproximates
end Runtime
