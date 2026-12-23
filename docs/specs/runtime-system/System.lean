/- Runtime request protocol. A key is one AUTOINCREMENT journal ID, never a
   command string. One transaction can change several keys simultaneously.
   This is a safety overapproximation: independent local steps may interleave
   even where the controller lock serializes them. -/
import Std

namespace Runtime

inductive Phase where
  | fresh | recorded | submitting | unknown | detached | delivered | closed
  deriving DecidableEq, Repr

inductive Event where
  | idle | record | enter | timeout | normalize | crash | discard | zero | settle | probe
  | retire | refuse | ack | wrongAck
  deriving DecidableEq, Repr

-- "zero" requires a zero-send witness. "retire" requires verified recovery.
-- "probe" includes native readback. Invalid transitions leave the row intact.
def step : Phase → Event → Phase
  | .fresh, .record => .recorded
  | .recorded, .enter => .submitting
  | .recorded, .refuse => .delivered
  | .submitting, .timeout | .recorded, .normalize | .submitting, .normalize => .unknown
  | .recorded, .crash | .submitting, .crash | .unknown, .crash => .detached
  | .recorded, .discard | .recorded, .zero | .submitting, .zero => .closed
  | .submitting, .settle | .unknown, .settle => .delivered
  | .submitting, .probe | .unknown, .probe | .detached, .probe => .delivered
  | .unknown, .retire | .detached, .retire => .delivered
  | .delivered, .ack => .closed
  | p, _ => p

abbrev Ledger := Nat → Phase
abbrev Batch := Nat → Event
def advance (s : Ledger) (b : Batch) : Ledger := fun i => step (s i) (b i)
def run (s : Ledger) : List Batch → Ledger
  | [] => s
  | b :: bs => run (advance s b) bs

def enters (s : Ledger) (i : Nat) : List Batch → Nat
  | [] => 0
  | b :: bs => (if s i = .recorded ∧ b i = .enter then 1 else 0)
               + enters (advance s b) i bs

def credit : Phase → Nat
  | .fresh | .recorded => 1
  | _ => 0

private theorem spend (p : Phase) (e : Event) :
    (if p = .recorded ∧ e = .enter then 1 else 0) + credit (step p e) ≤ credit p := by
  cases p <;> cases e <;> decide

-- Unbounded trace length and number of concurrent requests. Counts entry
-- into submission, NOT the number of native operations in a composite tool.
theorem atMostOnce (s : Ledger) (i : Nat) (bs : List Batch) :
    enters s i bs + credit (run s bs i) ≤ credit (s i) := by
  induction bs generalizing s with
  | nil => simp [enters, run]
  | cons b bs ih =>
    have h := spend (s i) (b i)
    have k := ih (advance s b)
    simp only [enters, run, advance] at *
    omega

def unresolved : Phase → Bool
  | .unknown | .detached => true
  | _ => false

def resolves : Event → Bool
  | .settle | .probe | .retire => true
  | _ => false

private theorem retain (p : Phase) (e : Event)
    (hp : unresolved p) (he : resolves e = false) : unresolved (step p e) := by
  cases p <;> cases e <;> simp_all [unresolved, resolves, step]

-- A different owner's confirmation, an ACK, crash or cancellation cannot
-- clear this owner's uncertainty. This also applies across repeated restarts.
theorem noSilentLoss (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : unresolved (s i)) (he : ∀ b ∈ bs, resolves (b i) = false) :
    unresolved (run s bs i) := by
  induction bs generalizing s with
  | nil => exact hp
  | cons b bs ih =>
    apply ih (advance s b) (retain _ _ hp (he b (by simp)))
    exact fun c hc => he c (by simp [hc])

private theorem keep (e : Event) (h : e ≠ .ack) : step .delivered e = .delivered := by
  cases e <;> simp_all [step]

theorem deliveryPersists (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : s i = .delivered) (he : ∀ b ∈ bs, b i ≠ .ack) :
    run s bs i = .delivered := by
  induction bs generalizing s with
  | nil => exact hp
  | cons b bs ih =>
    apply ih (advance s b)
    · simp only [advance, hp]
      exact keep _ (he b (by simp))
    · exact fun c hc => he c (by simp [hc])

-- Admission applies at a serialized dispatch boundary, after converting
-- abandoned recorded/submitting rows to unknown. Owner means same epoch.
def admits (s : Ledger) (owner : Nat → Bool) (recovery : Bool) : Prop :=
  ∀ j, s j ≠ .delivered ∧
    (recovery = true ∨ (s j ≠ .detached ∧ (s j = .unknown → owner j = true)))

theorem deliveryBlocksAll (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : s i = .delivered) (he : ∀ b ∈ bs, b i ≠ .ack) (owner : Nat → Bool) (r : Bool) :
    ¬ admits (run s bs) owner r :=
  fun ok => (ok i).1 (deliveryPersists s i bs hp he)

theorem orphanBlocksOrdinary (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : unresolved (s i)) (he : ∀ b ∈ bs, resolves (b i) = false)
    (owner : Nat → Bool) (ho : owner i = false) :
    ¬ admits (run s bs) owner false := by
  intro ok
  have h := (ok i).2
  have k := noSilentLoss s i bs hp he
  cases hx : run s bs i <;> simp_all [unresolved]

-- A crashed in-flight write blocks every future ordinary write until an
-- exact ACK, even if native readback or explicit recovery changes its phase.
-- This is independent of any later claims of ownership by a new epoch.
private theorem crashHold (p : Phase) (e : Event)
    (hp : p = .detached ∨ p = .delivered) (he : e ≠ .ack) :
    step p e = .detached ∨ step p e = .delivered := by
  rcases hp with rfl | rfl
  · cases e <;> simp_all [step]
  · exact Or.inr (keep e he)

private theorem holdTrace (s : Ledger) (i : Nat) (bs : List Batch)
    (hp : s i = .detached ∨ s i = .delivered)
    (he : ∀ b ∈ bs, b i ≠ .ack) :
    run s bs i = .detached ∨ run s bs i = .delivered := by
  induction bs generalizing s with
  | nil => exact hp
  | cons b bs ih =>
    apply ih (advance s b) (crashHold _ _ hp (he b (by simp)))
    exact fun c hc => he c (by simp [hc])

theorem crashIsolation (s : Ledger) (i : Nat) (bs : List Batch)
    (hs : s i = .submitting) (he : ∀ b ∈ bs, b i ≠ .ack) (owner : Nat → Bool) :
    ¬ admits (run s ((fun _ => .crash) :: bs)) owner false := by
  intro ok
  have h := ok i
  have k := holdTrace (advance s (fun _ => .crash)) i bs
    (by simp [advance, hs, step]) he
  simp only [run] at h
  rcases k with k | k <;> simp [k] at h

-- Conditional progress for any number of old requests: a verified recovery
-- settles the whole set, an exact ACK releases the receipt. Other rows are
-- fresh/closed. No fairness or responsiveness assumption about the engine.
def retireAll (s : Ledger) : Batch := fun i =>
  if unresolved (s i) then .retire else if s i = .submitting then .settle else .idle

theorem verifiedRecoveryReleases (s : Ledger) (recovery : Nat)
    (hr : s recovery = .submitting)
    (h : ∀ i, i ≠ recovery → s i = .unknown ∨ s i = .detached ∨ s i = .closed ∨ s i = .fresh)
    (owner : Nat → Bool) :
    ¬ admits (advance s (retireAll s)) owner true ∧
    admits (run s [retireAll s, fun _ => .ack]) owner false := by
  constructor
  · intro ok
    have k := (ok recovery).1
    simp [advance, retireAll, hr, unresolved, step] at k
  · intro i
    simp only [run, advance, retireAll]
    by_cases eq : i = recovery
    · simp [eq, hr, unresolved, step]
    · specialize h i eq
      rcases h with h | h | h | h <;> simp [h, unresolved, step]

-- Counterexample to unconditional progress: a fresh observation that cannot
-- establish the outcome is idle for this key. Every prefix remains blocked.
theorem waitWithoutEvidence (s : Ledger) (i n : Nat) (hp : s i = .detached)
    (owner : Nat → Bool) :
    ¬ admits (run s (List.replicate n (fun _ => .idle))) owner false := by
  have stable : run s (List.replicate n (fun _ => .idle)) = s := by
    induction n with
    | zero => rfl
    | succ n ih =>
      have unchanged : advance s (fun _ => .idle) = s := by
        funext k
        simp only [advance]
        cases s k <;> rfl
      rw [List.replicate_succ, run, unchanged, ih]
  rw [stable]
  intro h
  have k := (h i).2
  simp [hp] at k

#print axioms waitWithoutEvidence
#print axioms atMostOnce
#print axioms noSilentLoss
#print axioms deliveryBlocksAll
#print axioms orphanBlocksOrdinary
#print axioms crashIsolation
#print axioms verifiedRecoveryReleases

end Runtime
