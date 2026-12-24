import JournalStages

namespace Runtime.GovernmentReceipt
open Runtime.ChoiceScope Runtime.Choices Runtime.ChoiceOutput Runtime.Government
open Runtime.GovernmentRun Runtime.GovernmentWire Runtime.Observation Runtime.Transport
open Runtime.Data Runtime.Json

-- Keep the exact frame from the first accepted attempt for the response.
def choose (i : Intent) (w : ChoiceScope.World) : List GovernmentRun.Attempt →
    Option (String × GovernmentRun.Attempt)
  | [] => none
  | p :: rs => do
    let lines ← runPackets p.wire p.packets
    let decision := windowAt w lines
    if decision.2 then none else
    if decision.1 then ((parse i p).map (·,p)).orElse fun _ => choose i w rs
    else choose i w rs

theorem choiceOrigin (i : Intent) (w : ChoiceScope.World) (rs : List GovernmentRun.Attempt) :
    (choose i w rs).map Prod.fst = GovernmentRun.execute i w rs ∧
    ∀ s p, choose i w rs = some (s,p) → p ∈ rs ∧ parse i p = some s := by
  induction rs with
  | nil => simp [choose,GovernmentRun.execute]
  | cons p rs ih =>
    rw [choose,GovernmentRun.execute]
    cases h : runPackets p.wire p.packets with
    | none => simp
    | some rows =>
      cases a : (windowAt w rows).2 <;> cases b : (windowAt w rows).1 <;>
        cases c : parse i p <;> simp [a,b,c,ih.1] <;> grind

def detailLine (p : GovernmentRun.Attempt) : Option (String × String) := do
  let lines ← runPackets p.wire p.packets
  let [_,_,_,_,tag,text] ← uniqueRow lines true 6 | none
  return (tag,text)

theorem readDetail (a : Choices.Input) (i : Intent) (p : GovernmentRun.Attempt)
    (r : Reading) (key : Allowed i.token) (ok : Allowed i.target) (wire : E1 a i p r)
    (s : String) (yes : parse i p = some s) :
    ∃ tag, readback r.facts = some tag ∧ status tag = s ∧ r.facts.request = i.target ∧
      detailLine p = some (tag,formatDetail r.facts tag p.finish p.duration) := by
  have frames := channelExact _ _ _ _ wire
  have done : p.complete = true := by
    cases h : p.complete <;> simp [parse,frames,h] at yes ⊢
  have valid := (commandPhase a i p r key ok wire done).symm.trans yes
  have cond : Bound a i r := by
    apply Classical.byContradiction
    intro bad
    unfold check governmentOutcome at valid
    unfold Bound at bad
    rw [ite_eq_right bad] at valid
    contradiction
  have req : r.facts.request = i.target := by simp [Bound,authentic] at cond; grind
  unfold check governmentOutcome at valid
  have admitted := cond
  unfold Bound at admitted
  rw [ite_eq_left admitted] at valid
  obtain ⟨tag,label,eq⟩ := Option.map_eq_some_iff.mp valid
  refine ⟨tag,label,eq,req,?_⟩
  have target : Allowed r.facts.request := req.symm ▸ ok
  have text : Allowed (formatDetail r.facts tag p.finish p.duration) := by
    unfold formatDetail
    split
    · exact (printedInterval _ _ _ target).1
    · exact target
  have row := (exactRows (payload p.lo) (payload p.hi) i.token r.facts tag
    (formatDetail r.facts tag p.finish p.duration) key target (outputLabel _ _ label) text).1
  have unique := (playerChoiceRow _ _ 6 _).mpr ⟨row,rfl⟩
  simp only [detailLine,frames,done,↓reduceIte,sent,guarded,cond,printedRows _ _ _ _ _ _ _ _ label,
    Bind.bind,Option.bind_some,unique]
  rfl

-- Semantics of %.0f on positive exactly representable integers. This
-- relates only formatted digits to native numbers, independently of the
-- Python regex, row lookup, return type, result status or SQL commit.
def Formatted (v : Invocation) :=
  ∀ p ∈ v.reads, ∀ idx hash noop, Eligible v.native.prepare v.intent.target idx hash noop →
    let x := (link v.native idx hash noop p.reading).facts
    readback x = some "GOVERNMENT_CHANGE_STARTED" →
      (baseTen p.finish.text.toList : Int) = x.ending ∧ (baseTen p.duration.text.toList : Int) = x.duration

def transitionData (v : Invocation) (ending duration : Int) : Value :=
  .object [("version",.integer 1),("kind",.text "action"),("status",.text "started"),("code",.null),
    ("data",.object [("action",.text "change_government"),
      ("entity",.array [.text "player",.integer v.intent.owner]),("request_id",.text v.rid),
      ("submitted",.flag true),("target",.text v.intent.target),("anarchy_until",.integer ending),
      ("remaining",.integer duration)])]

def response (v : Invocation) (s : String) (p : GovernmentRun.Attempt) :
    Option (String × Value) := do
  let (tag,text) ← detailLine p
  let (ending,duration) := captures v.intent.target text
  return (tag ++ "|" ++ text,if s == "started" then transitionData v ending duration else outcome v)

theorem selectedPayload (v : Invocation) (idx hash : Int) (noop : Bool)
    (ready : Eligible v.native.prepare v.intent.target idx hash noop)
    (key : Allowed v.intent.token) (target : Allowed v.intent.target) (wire : source v) (digits : Formatted v)
    (phase : String) (p : GovernmentRun.Attempt)
    (picked : choose v.intent v.scope v.reads = some (phase,p)) :
    let x := (link v.native idx hash noop p.reading).facts
    (phase = "confirmed" ∧ response v phase p = some (message v noop,outcome v)) ∨
    (phase = "started" ∧ x.ending = x.turn + x.duration ∧ x.duration > 0 ∧
      response v phase p = some ("GOVERNMENT_CHANGE_STARTED|" ++ detailText v.intent.target p.finish p.duration,
        transitionData v x.ending x.duration)) := by
  obtain ⟨mem,ok⟩ := (choiceOrigin ..).2 _ _ picked
  have frames := wire idx hash noop ((governmentPreflight ..).mpr ready) p mem
  obtain ⟨tag,label,eq,req,row⟩ := readDetail _ _ _ _ key target frames phase ok
  subst phase
  let x := (link v.native idx hash noop p.reading).facts
  change readback x = some tag at label
  change x.request = v.intent.target at req
  change detailLine p = some (tag,formatDetail x tag p.finish p.duration) at row
  by_cases started : tag = "GOVERNMENT_CHANGE_STARTED"
  · subst tag
    have vals := digits p mem idx hash noop ready label
    have h := (startedExact _).mp label
    right
    refine ⟨rfl,h.2.2.2.2.2.2.2.1,h.2.2.2.2.1,?_⟩
    simp [response,row,status,formatDetail,req,intervalValues,vals.1,vals.2]
  · have name : tag = GovernmentReceipt.label noop := by
      have same : x.noop = noop := rfl
      unfold readback at label
      split at label
      · contradiction
      split at label
      · split at label
        · simpa [GovernmentReceipt.label,same,eq_comm] using label
        · contradiction
      · split at label <;> grind
    left
    simp [response,row,status,formatDetail,started,req,message,← name]

end Runtime.GovernmentReceipt
