import ScopeWire

namespace Runtime.GovernmentRun
open Runtime.Choices Runtime.Government Runtime.GovernmentWire Runtime.Transport
open Runtime.Observation Runtime.ChoiceScope Runtime.ChoiceOutput Runtime.Delivery

-- Both observations refer to the same command, on opposite sides of
-- the native getters. Incomplete primitive observations retain good fields.
structure Attempt where
  lo : RawProbe
  hi : RawProbe
  reading : Reading
  reason : String
  finish : DecimalPrint
  duration : DecimalPrint
  wire : String
  packets : List Transport.Packet
  complete : Bool

-- A failing shared pcall guard emits only an observation with its reason.
-- The false found bit forces this path without interpreting any getters.
def guarded (a : Choices.Input) (i : Intent) (r : Reading) :=
  if Bound a i r then r.facts else { r.facts with found := false, request := i.target }

def sent (a : Choices.Input) (i : Intent) (p : Attempt) (r : Reading) :=
  nativePrint (payload p.lo) (payload p.hi) i.token (guarded a i r) p.finish p.duration p.reason

def E1 (a : Choices.Input) (i : Intent) (p : Attempt) (r : Reading) :=
  Channel p.wire (sent a i p r) p.packets p.complete

def parse (i : Intent) (p : Attempt) :=
  (runPackets p.wire p.packets).bind fun lines => (readPhase i.token i.target lines).map phaseText

theorem commandPhase (a : Choices.Input) (i : Intent) (p : Attempt) (r : Reading)
    (ticket : Allowed i.token) (target : Allowed i.target)
    (wire : E1 a i p r) (done : p.complete) :
    parse i p = check a i r := by
  unfold E1 sent at wire
  unfold parse
  rw [channelExact _ _ _ _ wire,done]
  unfold check governmentOutcome
  by_cases yes : Bound a i r = true
  · have req : r.facts.request = i.target := by
      simp [Bound,authentic] at yes
      grind
    have valid := printedDelivery (payload p.lo) (payload p.hi) i r p.finish p.duration p.reason ticket
      (req.symm ▸ target)
    have eq := receivedSample a i _ valid
    simp only [received,yes,↓reduceIte] at eq
    simp only [guarded,yes,↓reduceIte,Option.bind_some]
    exact eq
  · have no : readback (guarded a i r) = none := by simp [guarded,yes,readback]
    let row := {r with facts := guarded a i r}
    have valid := printedDelivery (payload p.lo) (payload p.hi) i row p.finish p.duration p.reason ticket
      (by simp only [row,guarded,yes]; exact target)
    unfold Delivered at valid
    simp only [row,no] at valid
    obtain ⟨line,mem,observed⟩ := valid
    unfold Bound at yes
    rw [ite_eq_right yes]
    cases eq : readPhase i.token i.target ((nativePrint (payload p.lo) (payload p.hi) i.token
        (guarded a i r) p.finish p.duration p.reason).filter (· != "---END---")) with
    | none => simp [eq]
    | some phase =>
      obtain ⟨_,_,out,_⟩ := (governmentLines ..).mp eq
      exact False.elim ((out.1 line mem).2.2.2 rfl observed)

-- A broken stream ends this call. A scope mismatch persists on the
-- pending request, even if later observations match the original world.
def execute (i : Intent) (w : ChoiceScope.World) : List Attempt → Option String
  | [] => none
  | p :: rest =>
    match runPackets p.wire p.packets with
    | none => none
    | some rows =>
    let decision := windowAt w rows
    if decision.2 then none else
    if decision.1 then (parse i p).orElse (fun _ => execute i w rest)
    else execute i w rest

def differs (w : ChoiceScope.World) (p : Probe) :=
  p.civ.any (· != w.civ) || p.seed.any (· != w.seed) ||
    p.turn.any (· != w.turn) || p.owner.any (· != w.owner)

def known (p : Probe) := p.civ.isSome && p.seed.isSome && p.turn.isSome && p.owner.isSome

def classifyRead (w : ChoiceScope.World) (p : Attempt) : Read Reading :=
  if !p.complete then .conflict
  else if differs w p.lo.value || differs w p.hi.value then .conflict
  else if known p.lo.value && known p.hi.value then .sample p.reading else .missing

theorem normalizedWindow (w : ChoiceScope.World) (p q : Probe) :
    let decision := bracket w [some p] [some q] false
    (decision.2 = (differs w p || differs w q)) ∧
    (decision.1 = (known p && known q && !(differs w p || differs w q))) := by
  have value {α : Type} [BEq α] [LawfulBEq α] (v : Option α) (x : α) :
      v.any (· != x) ↔ ∃ y, v = some y ∧ y ≠ x := by
    cases v <;> simp
  have diff (r : Probe) : differs w r ↔ Differs w r := by
    simp only [differs,Bool.or_eq_true,value,Differs,or_assoc]
  have ready (r : Probe) : known r ↔ Complete r := by
    simp [known,Complete,Option.isSome_iff_ne_none,and_assoc]
  constructor <;> apply Bool.eq_iff_iff.mpr <;>
    simp only [(scopeWindow ..).1,(scopeWindow ..).2,Bool.and_eq_true,Bool.or_eq_true,
      Bool.not_eq_true',← Bool.not_eq_true,diff,ready] <;>
    simp [Window,Conflict,and_assoc]

theorem nativePolling (a : Choices.Input) (i : Intent) (w : ChoiceScope.World) (rs : List Attempt)
    (bind : Reading → Reading) (ticket : Allowed i.token) (target : Allowed i.target)
    (wire : ∀ p ∈ rs, E1 a i p (bind p.reading)) :
    execute i w rs = poll (fun r => check a i (bind r)) (rs.map (classifyRead w)) := by
  induction rs with
  | nil => rfl
  | cons p rest ih =>
    have next := ih (fun p mem => wire p (by simp [mem]))
    have transport := wire p (by simp)
    have reception := channelExact _ _ _ _ transport
    have bits := normalizedWindow w p.lo.value p.hi.value
    rw [execute,List.map_cons]
    cases done : p.complete with
    | false => simp [reception,done,classifyRead,poll]
    | true =>
      have equal := commandPhase a i p _ ticket target transport done
      cases conflict : (differs w p.lo.value || differs w p.hi.value) <;>
        cases valid : (known p.lo.value && known p.hi.value) <;>
        simp only [reception,done,sent,printedScope,Bool.false_eq_true,↓reduceIte,bits.1,bits.2,
          classifyRead,conflict,valid,equal,next] <;> rfl

end Runtime.GovernmentRun
