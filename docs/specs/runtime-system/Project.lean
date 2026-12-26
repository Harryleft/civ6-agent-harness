import Observed

namespace Runtime.Project

-- The ABI is specified over digits, independent of the implementations of
-- printf in Lua and the decimal parser in Python. The conformance checks
-- exercise these two runtime boundaries separately.
def digits (n : Nat) : List Nat :=
  if n < 10 then [n] else n % 10 :: digits (n / 10)
termination_by n
decreasing_by omega

def readDigits : List Nat → Nat
  | [] => 0
  | d :: ds => d + 10 * readDigits ds

theorem exactMagnitude (n : Nat) : readDigits (digits n) = n := by
  induction n using Nat.strongRecOn with
  | ind n ih =>
    rw [digits]
    split
    · simp [readDigits]
    · rw [readDigits, ih (n / 10) (by omega)]
      omega

theorem validDigit (n d : Nat) (h : d ∈ digits n) : d < 10 := by
  induction n using Nat.strongRecOn with
  | ind n ih =>
    rw [digits] at h
    split at h
    · simp at h
      omega
    · rcases List.mem_cons.mp h with e | tail
      · omega
      · exact ih _ (by omega) tail

def encode (x : Int) := (decide (x < 0), (digits x.natAbs).reverse)

def decode (v : Bool × List Nat) : Int :=
  let n : Int := readDigits v.2.reverse
  if v.1 then -n else n

theorem signedRoundTrip (x : Int) : decode (encode x) = x := by
  simp [decode, encode, exactMagnitude]
  split <;> omega

theorem wireEquality (a b : Int) : decode (encode a) = b ↔ a = b := by
  rw [signedRoundTrip]

-- Compliance at the dispatch boundary. readOnly here is the public capability,
-- not a claim of referential transparency (a probe may deliver a receipt).
def kindOK (c : Contract) : Bool :=
  (c.readOnly == (match c.kind with
     | .read | .localQuery | .probe | .status => true
     | _ => false)) &&
  (c.gameIO == (match c.kind with
     | .localQuery | .ack | .status => false
     | _ => true)) &&
  c.allowed == c.expected

set_option maxRecDepth 8192 in
set_option maxHeartbeats 4000000 in
theorem catalogExact : entries.all kindOK = true := by decide

theorem entryOK (c : Contract) (h : c ∈ entries) : kindOK c = true :=
  List.all_eq_true.mp catalogExact c h

theorem ordinaryWrite (c : Contract) (h : c ∈ entries) (k : c.kind = .write) :
    c.readOnly = false ∧ c.gameIO = true ∧ c.allowed = c.expected := by
  have ok := entryOK c h
  simp [kindOK, k] at ok
  exact ⟨ok.1.1, ok.1.2, ok.2⟩

def expectedArgs (a : Arg) (x y imp : Bool) : Bool :=
  match a with
  | .coords => x && y
  | .improve => imp && (x == y)
  | .spread => x == y
  | .noTarget => !x && !y && !imp
  | .coordsOnly => x && y && !imp
  | .optionalPair => (x == y) && !imp
  | .free => true

theorem argumentExact (a : Arg) (x y imp : Bool) :
    observedArgs a x y imp = expectedArgs a x y imp := by
  cases a <;> cases x <;> cases y <;> cases imp <;> rfl

-- Inputs: same world, bound token, native return, idle engine, correct
-- asset and correct debit. Other fixture predicates are held fixed.
theorem purchaseExact (a b c d e f : Bool) :
    observedPurchase a b c d e f = (a && b && c && d && e && f) := by
  cases a <;> cases b <;> cases c <;> cases d <;> cases e <;> cases f <;> rfl

def wanted (s : State) (p : Probe) : State :=
  if s != .ready then s else
  match p with
  | .lost | .storage => .interrupted
  | .mismatch => .conflict
  | .positive => .delivered
  | _ => .ready

theorem probeExact (s : State) (p : Probe) : observedNext s p = wanted s p := by
  cases s <;> cases p <;> rfl

def asPhase : State → Phase
  | .delivered => .delivered
  | _ => .detached

def asEvent (s : State) (p : Probe) : Event :=
  if pythonWitness true (s == .conflict) (s == .interrupted) true (p != .foreignId) &&
      s != .delivered && p == .positive then .probe else .idle

theorem probeSimulates (s : State) (p : Probe) :
    step (asPhase s) (asEvent s p) = asPhase (observedNext s p) := by
  cases s <;> cases p <;> rfl

def after (s : State) : List Probe → State
  | [] => s
  | p :: ps => after (observedNext s p) ps

theorem stickyFailure (s : State) (ps : List Probe) (bad : s = .interrupted ∨ s = .conflict) :
    after s ps = s := by
  induction ps with
  | nil => rfl
  | cons p ps ih =>
    have fixed : observedNext s p = s := by
      rcases bad with rfl | rfl <;> cases p <;> rfl
    rw [after, fixed, ih]

-- Each probe may be interleaved with an arbitrary batch on all other keys.
-- The original key has no explicit recovery or ACK in this interval.
def weave (i : Nat) (s : State) : List (Probe × Batch) → List Batch
  | [] => []
  | (p,other) :: xs =>
      (fun j => if j = i then asEvent s p else other j) :: weave i (observedNext s p) xs

theorem wholeTrace (i : Nat) (s : State) (l : Ledger) (xs : List (Probe × Batch))
    (start : l i = asPhase s) :
    run l (weave i s xs) i = asPhase (after s (xs.map Prod.fst)) := by
  induction xs generalizing s l with
  | nil => exact start
  | cons x xs ih =>
    rcases x with ⟨p,other⟩
    simp only [weave, run, List.map_cons, after]
    apply ih
    simp [advance, start, probeSimulates]

-- Compose the observed SQLite transitions, source-extracted Python
-- predicates and the complete registry. The conclusion holds at each
-- represented boundary, including the empty prefix.
theorem interruptedBlocksEveryOrdinaryWrite (i : Nat) (s : State)
    (l : Ledger) (xs : List (Probe × Batch)) (start : l i = asPhase s)
    (bad : s = .interrupted ∨ s = .conflict)
    (rs : List Row) (receipt : Bool) (own : Nat → Bool)
    (h : Represents rs receipt (run l (weave i s xs)) own)
    (c : Contract) (hc : c ∈ entries) (k : c.kind = .write) :
    pythonReject c.readOnly receipt (rs.any Row.orphan) false = true := by
  have endState := wholeTrace i s l xs start
  rw [stickyFailure s _ bad] at endState
  have detached : asPhase s = .detached := by rcases bad with rfl | rfl <;> rfl
  rw [(ordinaryWrite c hc k).1]
  apply (show ∀ b : Bool, (b = false → False) → b = true by decide)
  intro pass
  have permit := ((dispatchExact rs receipt false _ own h).mp pass i).2
  exact (permit.resolve_left (by decide)).1 (endState.trans detached)

-- A statement about ALL internal effects of arbitrary extension code would
-- be strictly stronger than the protocol claim about journal submissions.
theorem extensionCounterexample : ¬ extensionCount ≤ 1 := by decide

-- A lossless representation for the two predicates used at admission.
-- Key 0 is the existential delivery flag. Indices i+1 denote rows in the
-- SQL result, not database IDs. Inactive slots cannot affect admission.
def projection (rs : List Row) (delivery : Bool) : Ledger
  | 0 => if delivery then .delivered else .closed
  | i+1 => match rs[i]? with
    | none => .closed
    | some r => r.phase

def ownership (rs : List Row) : Nat → Bool
  | 0 => false
  | i+1 => (rs[i]?.map Row.owned).getD false

theorem representation (rs : List Row) (d : Bool) :
    Represents rs d (projection rs d) (ownership rs) := by
  constructor
  · constructor
    · intro h
      exact ⟨0, by simp [projection,h]⟩
    · rintro ⟨i,h⟩
      cases i with
      | zero => cases d <;> simp_all [projection]
      | succ i =>
        cases e : rs[i]? with
        | none => simp [projection,e] at h
        | some r => cases q : r.old <;> simp [projection,e,Row.phase,q] at h
  · intro r hr
    obtain ⟨i,hi⟩ := List.mem_iff_getElem?.mp hr
    exact ⟨i+1, by simp [projection,hi], by simp [ownership,hi]⟩
  · intro i h
    cases i with
    | zero => cases d <;> simp [projection] at h
    | succ i =>
      cases e : rs[i]? with
      | none => simp [projection,e] at h
      | some r =>
        exact ⟨r, List.mem_of_getElem? e, by simp [projection,e], by simp [ownership,e]⟩

theorem allWriteBoundaries (c : Contract) (hc : c ∈ entries)
    (k : c.kind = .write ∨ c.kind = .external ∨ c.kind = .recovery)
    (rs : List Row) (d : Bool) :
    pythonReject c.readOnly d (rs.any Row.orphan) (c.kind == .recovery) = false ↔
      admits (projection rs d) (ownership rs) (c.kind == .recovery) := by
  have ok := entryOK c hc
  have isWrite : c.readOnly = false := by
    rcases k with k | k | k <;> simp [kindOK, k] at ok <;> exact ok.1.1
  rw [isWrite]
  exact dispatchExact _ _ _ _ _ (representation rs d)

-- Distinguish a busy engine from a changed world. Both withhold a
-- receipt today, only a changed world forbids ordinary confirmation later.
def purchaseEvent (world bound returned idle asset debit : Bool) : Probe :=
  if !world then .mismatch
  else if observedPurchase world bound returned idle asset debit then .positive
  else if !idle then .busy else .missing

theorem purchaseToLedger (a b c d e f : Bool) :
    step .detached (asEvent .ready (purchaseEvent a b c d e f)) = .delivered ↔
    a = true ∧ b = true ∧ c = true ∧ d = true ∧ e = true ∧ f = true := by
  cases a <;> cases b <;> cases c <;> cases d <;> cases e <;> cases f <;> decide

theorem missingRecovers (a b : Probe) (ha : a = .busy ∨ a = .missing ∨ a = .foreignId)
    (hb : b = .positive) : after .ready [a,b] = .delivered := by
  rcases ha with rfl | rfl | rfl <;> rw [hb] <;> rfl

-- No combination of reads can authorize a fresh ordinary write before a
-- verified recovery or an ACK, even when the final probe was successful.
theorem barrierUntilResolution (i : Nat) (l : Ledger) (xs : List (Probe × Batch))
    (start : l i = .detached)
    (rs : List Row) (receipt : Bool) (own : Nat → Bool)
    (h : Represents rs receipt (run l (weave i .ready xs)) own)
    (c : Contract) (hc : c ∈ entries) (k : c.kind = .write) :
    pythonReject c.readOnly receipt (rs.any Row.orphan) false = true := by
  have endState := wholeTrace i .ready l xs start
  rw [(ordinaryWrite c hc k).1]
  apply (show ∀ b : Bool, (b = false → False) → b = true by decide)
  intro pass
  have permit := (dispatchExact rs receipt false _ own h).mp pass i
  rw [endState] at permit
  cases eq : after .ready (xs.map Prod.fst) <;> simp [eq, asPhase] at permit

-- No number of mismatched ACKs can release ANY journaled write, even
-- a recovery. All other active rows may be arbitrary at the final gate.
theorem wrongAcksBlockWrites (current : Nat) (xs : List (Nat × Bool))
    (wrong : ∀ x ∈ xs, x.1 ≠ current ∨ x.2 = false)
    (c : Contract) (hc : c ∈ entries)
    (k : c.kind = .write ∨ c.kind = .external ∨ c.kind = .recovery)
    (rs : List Row) :
    pythonReject c.readOnly
        (xs.foldl (fun receipt x => remaining receipt x.1 x.2) (some current)).isSome
        (rs.any Row.orphan) (c.kind == .recovery) = true := by
  rw [wrongAcks current xs wrong]
  apply (show ∀ b : Bool, (b = false → False) → b = true by decide)
  intro pass
  exact ((allWriteBoundaries c hc k rs true).mp pass 0).1 rfl

theorem endpointBlocks (current : Nat) (xs : List Attempt)
    (wrong : ∀ x ∈ xs, x.id ≠ current ∨ x.valid = false ∨ x.finish = .abort)
    (c : Contract) (hc : c ∈ entries)
    (k : c.kind = .write ∨ c.kind = .external ∨ c.kind = .recovery)
    (rs : List Row) :
    pythonReject c.readOnly (endpointTrace (some current) xs).isSome
      (rs.any Row.orphan) (c.kind == .recovery) = true := by
  rw [traceExact]
  apply wrongAcksBlockWrites current _ _ c hc k rs
  intro x hx
  obtain ⟨a,ha,rfl⟩ := List.mem_map.mp hx
  rcases wrong a ha with diff | invalid | abort
  · exact .inl diff
  · exact .inr (by simp [Attempt.durable, invalid])
  · exact .inr (by simp [Attempt.durable, abort])

#print axioms endpointBlocks

#print axioms wrongAcksBlockWrites
#print axioms representation
#print axioms allWriteBoundaries
#print axioms purchaseToLedger
#print axioms missingRecovers
#print axioms barrierUntilResolution
#print axioms exactMagnitude
#print axioms validDigit
#print axioms signedRoundTrip
#print axioms wireEquality
#print axioms catalogExact
#print axioms ordinaryWrite
#print axioms argumentExact
#print axioms purchaseExact
#print axioms probeExact
#print axioms probeSimulates
#print axioms stickyFailure
#print axioms wholeTrace
#print axioms interruptedBlocksEveryOrdinaryWrite
#print axioms extensionCounterexample

-- One original request, no explicit replacement or recovery. Other keys
-- contribute their own orphan and delivery flags at the final dispatch.
inductive Signal where
  | read (p : Probe)
  | sign (id : Nat) (valid : Bool)

def flowStep (key : Nat) : Option State → Signal → Option State
  | none, _ => none
  | some s, .read p => some (observedNext s p)
  | some .delivered, .sign id valid =>
    (remaining (some key) id valid).map (fun _ => State.delivered)
  | some s, .sign _ _ => some s

-- Independent trace specification: skip premature acknowledgements and
-- retryable reads. The first decisive read must be positive, and a matching
-- valid acknowledgement must occur strictly later.
def hasSignature (key : Nat) (xs : List Signal) : Bool :=
  xs.any (fun x => match x with
    | .sign id valid => valid && id == key
    | .read _ => false)

def resolvesInOrder (key : Nat) : List Signal → Bool
  | [] => false
  | .read .positive :: xs => hasSignature key xs
  | .read .mismatch :: _ | .read .storage :: _ | .read .lost :: _ => false
  | _ :: xs => resolvesInOrder key xs

def fulfilled (key : Nat) (xs : List Signal) : Option State → Bool
  | none => true
  | some .delivered => hasSignature key xs
  | some .ready => resolvesInOrder key xs
  | _ => false

theorem interleavedExact (key : Nat) (xs : List Signal) (s : Option State) :
    (xs.foldl (flowStep key) s).isNone = fulfilled key xs s := by
  induction xs generalizing s with
  | nil => cases s with
    | none => rfl
    | some t => cases t <;> rfl
  | cons x xs ih =>
    rw [List.foldl_cons, ih]
    cases s with
    | none => rfl
    | some t =>
      cases x with
      | read p => cases t <;> cases p <;> rfl
      | sign id valid =>
        cases t <;> try rfl
        by_cases h : id = key
        · subst id
          cases valid <;> simp [flowStep, remainingExact, fulfilled, hasSignature]
        · cases valid
          · rfl
          · simp [flowStep, remainingExact, fulfilled, hasSignature, h, Ne.symm h]

def finalReject (c : Contract) (rs : List Row) (otherReceipt : Bool)
    (s : Option State) : Bool :=
  pythonReject c.readOnly (otherReceipt || s == some .delivered)
    (rs.any Row.orphan || (s.isSome && s != some .delivered)) false

theorem readAckWriteExact (key : Nat) (xs : List Signal)
    (c : Contract) (hc : c ∈ entries) (k : c.kind = .write)
    (rs : List Row) (otherReceipt : Bool) :
    finalReject c rs otherReceipt (xs.foldl (flowStep key) (some .ready)) = false ↔
      resolvesInOrder key xs = true ∧ otherReceipt = false ∧ rs.any Row.orphan = false := by
  change _ ↔ fulfilled key xs (some .ready) = true ∧ _
  rw [← interleavedExact]
  unfold finalReject
  rw [(ordinaryWrite c hc k).1]
  cases xs.foldl (flowStep key) (some .ready) with
  | none => cases otherReceipt <;> cases rs.any Row.orphan <;> decide
  | some s => cases s <;> cases otherReceipt <;> cases rs.any Row.orphan <;> decide

#print axioms interleavedExact
#print axioms readAckWriteExact
end Runtime.Project
