import Terms

namespace Runtime.Lang

def asBool : V → Option Bool
  | .flag b => some b
  | _ => none

def parseFlag : V → Option Bool
  | .text "1" => some true
  | .text "0" => some false
  | _ => none

theorem protectedFact (v : V) : parseFlag (fact v) = asBool v := by
  cases v with
  | flag b => cases b <;> rfl
  | _ => rfl

-- A known blocker takes priority over missing information in later fields.
def priority (x y z t : Option Bool) : V :=
  if x == some true then .text "BLOCKED"
  else if y == some true then .text "QUEUED_MOVE_CURRENT"
  else if z == some true then .text "UNITS_HAVE_MOVES"
  else if t == some true then .text "CITY_RANGE_ATTACK"
  else if [x,y,z,t].contains none then .text "READINESS_UNKNOWN"
  else .text "NONE"

set_option maxHeartbeats 2000000 in
theorem reasonExact (x y z t : Option Bool) :
    luaReason x y z t = priority x y z t ∧ pyReason x y z t = priority x y z t ∧
    (luaReason x y z t = .text "NONE" ↔
      x = some false ∧ y = some false ∧ z = some false ∧ t = some false) := by
  rcases x with _ | (_|_) <;> rcases y with _ | (_|_) <;> rcases z with _ | (_|_) <;> rcases t with _ | (_|_)
  all_goals decide +kernel

def coreReady (a c p : Option Bool) (errors : Bool) (r : Local) :=
  a == some true && c == some true && p == some false && !errors && r != .unknown

set_option maxHeartbeats 3000000 in
theorem statusExact (a c p : Option Bool) (errors : Bool) (r : Local) :
    (pyReady a c p errors r = .flag true ↔ coreReady a c p errors r = true) ∧
    (pyPhase a c p errors r = .text "LOCAL_READY" ↔
      coreReady a c p errors r = true ∧ r ≠ .blocked) := by
  rcases a with _ | (_|_) <;> rcases c with _ | (_|_) <;> rcases p with _ | (_|_) <;> cases errors <;> cases r
  all_goals decide +kernel

-- UI returns the negation of processing. Only a boolean false from the
-- native processing call can produce a positive ready bit on that channel.
def flip : V → V
  | .flag b => .flag (!b)
  | .failed => .failed
  | _ => .absent

def readUI (x : V) := (parseFlag (fact (flip x))).map Bool.not

theorem processingExact (x : V) : readUI x = asBool x := by
  rw [readUI, protectedFact]
  cases x with
  | flag b => cases b <;> rfl
  | _ => rfl

theorem boolOnly (x : V) (b : Bool) : asBool x = some b ↔ x = .flag b := by
  cases x <;> simp [asBool]

def localClass (x y z t : Option Bool) : Local :=
  match luaReason x y z t with
  | .text "NONE" => .clear
  | .text "READINESS_UNKNOWN" => .unknown
  | _ => .blocked

theorem noBlocker (x y z t : Option Bool) :
    (localClass x y z t ≠ .unknown ∧ localClass x y z t ≠ .blocked) ↔
    x = some false ∧ y = some false ∧ z = some false ∧ t = some false := by
  rw [← (reasonExact x y z t).2.2]
  unfold localClass
  generalize luaReason x y z t = v
  split <;> simp_all

theorem localReadyExact (active complete processing : V) (errors : Bool)
    (x y z t : Option Bool) :
    pyPhase (parseFlag (fact active)) (parseFlag (fact complete)) (readUI processing)
       errors (localClass x y z t) = .text "LOCAL_READY" ↔
      active = .flag true ∧ complete = .flag true ∧ processing = .flag false ∧
      errors = false ∧ x = some false ∧ y = some false ∧ z = some false ∧ t = some false := by
  rw [protectedFact, protectedFact, processingExact, (statusExact ..).2]
  simp only [coreReady, Bool.and_eq_true, beq_iff_eq, boolOnly, Bool.not_eq_true',
     bne_iff_ne, and_assoc, noBlocker]

theorem advanceExact (before : Nat) (after : Option Nat) (ready : V) (sameWorld : Bool) :
    pyAdvance before after ready sameWorld = .flag true ↔
      (∃ n, after = some n ∧ before < n) ∧ ready = .flag true ∧ sameWorld = true := by
  cases after with
  | none => simp [pyAdvance, both, choose, truth]
  | some n =>
    by_cases h : before < n <;> cases ready <;>
      simp [pyAdvance, later, both, choose, same, truth, h, GT.gt, beq_iff_eq] <;> grind

-- At the polling guard an advanced turn must have been observed in the
-- same world. Interaction checks and the end-of-game path follow separately.
theorem advanceRequiresEvidence (before : Nat) (after : Option Nat) (sameWorld errors : Bool)
    (a c p : V) (localState : Local) :
    pyAdvance before after
      (pyReady (parseFlag (fact a)) (parseFlag (fact c)) (readUI p) errors localState)
      sameWorld = .flag true ↔
      (∃ n, after = some n ∧ before < n) ∧
      (a = .flag true ∧ c = .flag true ∧ p = .flag false ∧ errors = false ∧ localState ≠ .unknown)
      ∧ sameWorld = true := by
  rw [advanceExact, protectedFact, protectedFact, processingExact, (statusExact ..).1]
  simp only [coreReady, Bool.and_eq_true, beq_iff_eq, boolOnly, Bool.not_eq_true', bne_iff_ne, and_assoc]

#print axioms advanceExact
#print axioms advanceRequiresEvidence
#print axioms protectedFact
#print axioms reasonExact
#print axioms statusExact
#print axioms processingExact
#print axioms localReadyExact
end Runtime.Lang
