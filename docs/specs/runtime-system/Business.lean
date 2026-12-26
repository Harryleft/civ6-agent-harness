import Wire

namespace Runtime.Business
open Runtime.Project

-- Only the calls captured in Bound are quantified here. ''meaning'' can be
-- any common interpretation of a binding (not necessarily deterministic).
set_option maxRecDepth 4096 in
theorem callBinding : bound = required := by rfl

set_option maxRecDepth 4096 in
set_option maxHeartbeats 3000000 in
theorem allNames : bound.map Prod.fst = entries.map Contract.name := by rfl

theorem composedCalls {S : Type} (meaning : S → Option (String × String) → S)
    (s : S) (indices : List Nat) :
    indices.foldl (fun state i => meaning state bound[i]?) s =
    indices.foldl (fun state i => meaning state required[i]?) s := by
  rw [callBinding]

-- Opaque values may be instantiated with arbitrary identifiers, coordinates,
-- ballots or text. Parsing and upper-casing are uninterpreted operations.
-- Values omitted by Python have already been bound to their declared defaults.
def materialize {V : Type} (input : String → V) (literal : String → V)
    (upper parse : V → V) (journal : V) : Expr → V
  | .input name => input name
  | .literal value => literal value
  | .upper name => upper (input name)
  | .parsed name => parse (input name)
  | .journal _ => journal

def interpret {V : Type} (resolve : Expr → V) (row : Forward) :=
  (row.1, row.2.1, row.2.2.map fun pair => (pair.1, resolve pair.2))

set_option maxRecDepth 4096 in
theorem symbolicForward {V : Type} (input literal : String → V) (upper parse : V → V)
    (journal : V) (partition : Nat) :
    let apply := interpret (materialize input literal upper parse journal)
    forwarded[partition]?.map apply = intended[partition]?.map apply := by
  have eq : forwarded = intended := by rfl
  rw [eq]

#print axioms symbolicForward

-- A complete list semantics for one_row on classified lines. No ordering,
-- multiplicity or length bound. Splitting and prefix recognition are lexical inputs.
theorem oneExact (lines : List Line) (width : Nat → Bool) (row : List String) :
    readOne lines width = some row ↔
    (∀ l ∈ lines, l.forbidden = false) ∧
    (lines.filter Line.selected).map Line.fields = [row] ∧ width row.length = true := by
  have noBad : (∀ l ∈ lines, l.forbidden = false) ↔ lines.any Line.forbidden = false := by
    simp [List.any_eq_false]
  rw [noBad]
  unfold readOne
  generalize (lines.filter Line.selected).map Line.fields = rs
  cases lines.any Line.forbidden with
  | true => simp
  | false =>
    cases rs with
    | nil => simp
    | cons x xs =>
      cases xs with
      | nil =>
        cases h : width x.length <;> simp [h] <;> grind
      | cons y ys => simp

theorem unitExact (canonical : Bool) (actual requested : Nat) :
    pythonUnit canonical actual requested = true ↔
      canonical = true ∧ actual < 2^32 ∧
      ((requested < 65536 ∧ actual % 65536 = requested) ∨
       (requested ≥ 65536 ∧ actual = requested)) := by
  unfold pythonUnit
  have cap : actual < 2^32 ↔ actual ≤ 4294967295 := by omega
  rw [cap]
  split <;> rename_i h
  · simp [h, Nat.not_lt.mpr h, and_assoc]
  · simp [h, Nat.lt_of_not_ge h, and_assoc]

theorem otherGeneration (actual requested : Nat) (full : requested ≥ 65536)
    (different : actual ≠ requested) (canonical : Bool) :
    pythonUnit canonical actual requested = false := by
  simp [pythonUnit, full, different]

theorem effectExact (m : Mode) (k : Action) :
    pythonEffect m = k ↔
      (m = .spread ∧ k = .spread) ∨ (m = .inquisition ∧ k = .launch) ∨
      (m = .condemn ∧ k = .condemn) ∨
      ((m = .greatPerson ∨ m = .greatWork ∨ m = .prophet) ∧ k = .activate) := by
  cases m <;> cases k <;> decide

-- exact means equality after native subtraction, not real-number arithmetic.
theorem debitAgreement (exact free decreased : Bool) :
    luaItemDebit exact free decreased = pythonDebit exact free decreased ∧
    luaTileDebit exact free decreased = pythonDebit exact free decreased ∧
    (pythonDebit exact free decreased = true ↔ exact = true ∧ (free = true ∨ decreased = true)) ∧
    (free = false → decreased = false →
      luaItemPermit free decreased = false ∧ luaTilePermit free decreased = false) := by
  cases exact <;> cases free <;> cases decreased <;> decide

def cityEvidence (v : CityView) : Prop :=
  v.record ∧ v.token ∧ v.identifier ∧ v.action ∧ v.scope ∧ v.entered ∧ v.returned ∧
  v.started ∧ v.idle ∧ v.resolved ∧ v.plotExists ∧ v.samePlot

def cityEffect (a : Decision) (v : CityView) : Prop :=
  match a with
  | .keep => v.cityExists ∧ v.sameCity ∧ v.ours ∧ v.sameX ∧ v.sameY
  | .raze => v.removed ∧ v.emptyPlot ∧ v.gone
  | _ => v.cityExists ∧ v.transferEvent ∧ v.recipient ∧ v.sameX ∧ v.sameY ∧ v.founder ∧ v.gone

def sourceAllowed (a : Decision) (captured rebelled : Bool) : Prop :=
  match a with
  | .keep => captured ∨ rebelled
  | .reject => rebelled
  | _ => captured

theorem directiveExact (a : Decision) :
    directive a = match a with
      | .keep => "KEEP"
      | .reject => "REJECT"
      | .raze => "RAZE"
      | .libFounder => "LIBERATE_FOUNDER"
      | .libPrevious => "LIBERATE_PREVIOUS_OWNER" := by
  cases a <;> rfl

theorem cityExact (a : Decision) (v : CityView)
    (uniqueFive matchHeader captured rebelled : Bool) :
    (luaCity a v && pythonCity a uniqueFive matchHeader captured rebelled) = true ↔
      cityEvidence v ∧ cityEffect a v ∧ uniqueFive ∧ matchHeader ∧ sourceAllowed a captured rebelled := by
  cases a <;> simp [luaCity, pythonCity, cityEvidence, cityEffect, sourceAllowed, and_assoc]

-- With a single valid source, a successful observation cannot be classified
-- as a rejection of a captured city or a raze of a rebellion.
theorem noRazeRebellion (v : CityView) (uniqueFive matchHeader : Bool) :
    (luaCity .raze v && pythonCity .raze uniqueFive matchHeader false true) = false := by
  simp [pythonCity]

-- A custom religion carries a fourth field for its encoded name.
-- Both forms preserve the requested order of the two beliefs.
theorem religionExact (requested reported : List String)
    (uniqueRow sameHeader validStatus pantheon : Bool) :
    pythonReligion requested reported uniqueRow sameHeader validStatus pantheon = true ↔
      uniqueRow ∧ sameHeader ∧ validStatus ∧ reported = requested ∧
      reported.length = (if pantheon then 1 else if requested.length = 4 then 4 else 3) := by
  by_cases h : reported = requested
  · subst requested
    cases uniqueRow <;> cases sameHeader <;> cases validStatus <;> simp [pythonReligion]
  · simp [pythonReligion,h]

#print axioms religionExact

structure Reply where
  structured : Bool
  receipt : Bool
  failed : Bool
  valid : Bool
  coded : Bool
  good : Bool
  readOnly : Bool
  action : Bool
  confirmed : Bool
  flagged : Bool

def go (x : Reply) :=
  pythonContinue x.structured x.receipt x.failed x.valid x.coded x.good x.readOnly x.action x.confirmed x.flagged

def permitsNext (x : Reply) : Prop :=
  x.flagged = false ∧
  (if x.structured then
    x.receipt = false ∧ x.failed = false ∧ x.valid ∧ x.coded = false ∧ x.good ∧
    (x.readOnly ∨ (x.action ∧ x.confirmed))
   else x.readOnly = true)

theorem continueExact (x : Reply) : go x = true ↔ permitsNext x := by
  unfold go pythonContinue permitsNext
  cases x.structured <;> simp <;> grind

-- The failing child is recorded once. The rest of the batch is not evaluated.
def executed : List Reply → List Reply
  | [] => []
  | x :: xs => x :: (if go x then executed xs else [])

theorem stops (before rest : List Reply) (x : Reply)
    (ok : ∀ y ∈ before, permitsNext y) (halt : ¬ permitsNext x) :
    executed (before ++ x :: rest) = before ++ [x] := by
  induction before with
  | nil => simp [executed, continueExact, halt]
  | cons y ys ih =>
    have h := ok y (by simp)
    simp [executed, continueExact, h, ih (fun z hz => ok z (by simp [hz]))]

theorem unresolvedStops (before rest : List Reply) (x : Reply)
    (ok : ∀ y ∈ before, permitsNext y) (write : x.readOnly = false)
    (bad : x.structured = false ∨ x.receipt ∨ x.coded ∨ x.failed ∨
      x.valid = false ∨ x.confirmed = false ∨ x.action = false) :
    executed (before ++ x :: rest) = before ++ [x] := by
  apply stops before rest x ok
  unfold permitsNext
  split <;> grind

-- One complete purchase observation followed by arbitrary receipt attempts,
-- with no explicit recovery. A paid confirmation cannot be manufactured
-- by successful ACKs when native subtraction made no observable change.
def purchaseFlow (tile world token returned idle asset exact free decreased : Bool)
    (acks : List (Nat × Bool)) : List Signal :=
  .read (purchaseEvent world token returned idle asset
    (pythonDebit exact free decreased && (if tile then luaTileDebit exact free decreased else luaItemDebit exact free decreased))) ::
    acks.map (fun x => .sign x.1 x.2)

theorem noReadNoSuccess (key : Nat) (acks : List (Nat × Bool)) :
    resolvesInOrder key (acks.map (fun x => .sign x.1 x.2)) = false := by
  induction acks with
  | nil => rfl
  | cons x xs ih => exact ih

theorem paidWriteExact (key : Nat) (acks : List (Nat × Bool))
    (tile world token returned idle asset exact free decreased : Bool)
    (c : Contract) (hc : c ∈ entries) (k : c.kind = .write)
    (rs : List Row) (otherReceipt : Bool) :
    finalReject c rs otherReceipt
      ((purchaseFlow tile world token returned idle asset exact free decreased acks).foldl
        (flowStep key) (some .ready)) = false ↔
      world ∧ token ∧ returned ∧ idle ∧ asset ∧ exact ∧ (free ∨ decreased) ∧
      (∃ x ∈ acks, x.2 = true ∧ x.1 = key) ∧
      otherReceipt = false ∧ rs.any Row.orphan = false := by
  rw [readAckWriteExact key _ c hc k]
  have proof := debitAgreement exact free decreased
  have obs : ∀ a b d e f g : Bool, resolvesInOrder key
      (.read (purchaseEvent a b d e f g) :: acks.map (fun x => .sign x.1 x.2)) = true ↔
      a ∧ b ∧ d ∧ e ∧ f ∧ g ∧ (∃ x ∈ acks, x.2 = true ∧ x.1 = key) := by
    intro a b d e f g
    unfold purchaseEvent
    rw [purchaseExact]
    have signed : hasSignature key (acks.map (fun x => .sign x.1 x.2)) = true ↔
        ∃ x ∈ acks, x.2 = true ∧ x.1 = key := by
      simp [hasSignature, List.any_eq_true]
    split
    · simp_all [resolvesInOrder]
    · split
      · simp only [resolvesInOrder, signed]
        simp_all
      · split <;> simp only [resolvesInOrder, noReadNoSuccess] <;> grind
  unfold purchaseFlow
  rw [obs, proof.1, proof.2.1]
  simp [proof.2.2.1, and_assoc]

#print axioms paidWriteExact

#print axioms callBinding
#print axioms allNames
#print axioms composedCalls
#print axioms oneExact
#print axioms unitExact
#print axioms otherGeneration
#print axioms effectExact
#print axioms debitAgreement
#print axioms directiveExact
#print axioms cityExact
#print axioms noRazeRebellion
#print axioms continueExact
#print axioms stops
#print axioms unresolvedStops
end Runtime.Business
