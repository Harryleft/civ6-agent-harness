import PlayerReads

namespace Runtime.Choices
open Runtime.Government Runtime.Json Runtime.Data Runtime.Bridge Runtime.Keywords Runtime.Ingress

def Matches (i : Intent) (r : Ticket) (busy : Option Bool) : Prop :=
  r.token = i.token ∧ r.operation = i.operation ∧ r.target = i.target ∧ r.owner = i.owner ∧
    r.entered = !r.noop ∧ r.returned = !r.noop ∧ busy = some false

theorem authenticExact (i : Intent) (r : Ticket) (busy : Option Bool) :
    authentic i r busy = true ↔ Matches i r busy := by
  simp [authentic,Matches]
  grind

theorem researchOperation (x : Research) (target op arg : String) (hash : Int) :
    request x target = some (op,arg,hash) ↔
    x.name = target ∧ 0 ≤ x.index ∧ (x.repeatable ∨ x.completed = some false) ∧
    -1 ≤ x.current ∧ x.current ≠ x.index ∧ x.eligible = some true ∧ x.available ∧
    hash = x.hash ∧ ((x.civic ∧ op = "PROGRESS_CIVIC" ∧ arg = "PARAM_CIVIC_TYPE") ∨
      (x.civic = false ∧ op = "RESEARCH" ∧ arg = "PARAM_TECH_TYPE")) := by
  cases h : x.civic <;> simp [request,prepare,route,h] <;> grind

theorem researchReadback (i : Intent) (r : Ticket) (busy : Option Bool) (x : Research) (label : String) :
    readResearch i r busy x = some label ↔
    Matches i r busy ∧ x.afterName = i.target ∧ x.afterIndex = x.index ∧
    x.afterHash = x.hash ∧ 0 ≤ x.index ∧ x.after = x.index ∧
    label = (if r.noop then "ALREADY_SELECTED" else if x.civic then "PROGRESSING" else "RESEARCHING") := by
  cases h : x.civic <;> simp [readResearch,authenticExact,Matches,route,h] <;> grind

theorem activeIndexes (seen xs out : List Nat) :
    scanActive seen xs = some out ↔
    out = xs.reverse ++ seen ∧ xs.Nodup ∧ ∀ n ∈ xs, n ∉ seen := by
  induction xs generalizing seen with
  | nil => simp [scanActive,eq_comm]
  | cons v vs ih =>
    rw [scanActive]
    split <;> simp_all <;> grind

theorem activeMember (xs : List Nat) (n : Nat) :
    (scanActive [] xs).any (·.contains n) = true ↔ xs.Nodup ∧ n ∈ xs := by
  have h : (scanActive [] xs).any (·.contains n) = true ↔
      ∃ ys, scanActive [] xs = some ys ∧ n ∈ ys := by
    cases scanActive [] xs <;> simp
  rw [h]; simp [activeIndexes,and_assoc]

theorem dedicationReadback (d : Dedication) (noop : Bool) (label : String) :
    readDedication d noop = some label ↔ d.invalid = false ∧ d.now = d.era ∧
      d.index = d.target ∧ d.key = d.target ∧ d.found = d.name ∧
      d.active.Nodup ∧ d.target ∈ d.active ∧
      ((noop ∧ label = "DEDICATION_UNCHANGED") ∨
       (noop = false ∧ d.left = d.slots - 1 ∧ label = "DEDICATION_CHOSEN")) := by
  cases noop <;> simp only [readDedication,activeMember,Bool.and_eq_true,Bool.or_eq_true] <;> simp <;> grind

theorem governmentArgument (v : Value) :
    validArgs spec_change_government v = true ↔ ∃ s, v = .object [("government_type",.text s)] := by
  constructor
  · intro ok
    cases v <;> simp [validArgs,Value.isObject,fields] at ok
    rename_i xs
    obtain ⟨unique,known,_⟩ := (acceptedExact ..).mp ok
    simp [spec_change_government] at known
    cases xs with
    | nil => simp [accepted,select,spec_change_government] at ok
    | cons x xs =>
      obtain ⟨k,w⟩ := x
      have first : "government_type" = k := known k w (by simp)
      subst k
      cases xs with
      | nil => cases w <;> simp [accepted,select,spec_change_government,Shape.accepts] at ok ⊢
      | cons y ys =>
        have second : "government_type" = y.1 := known y.1 y.2 (by simp)
        simp [← second] at unique
  · rintro ⟨s,rfl⟩
    simp [validArgs,Value.isObject,fields,spec_change_government,accepted,keysExact,select,Shape.accepts]

structure Input where
  limit : Nat
  sdk : String → Option View
  raw : ByteArray

def parseGovernment (a : Input) : Option String := do
  let v ← dispatch (codec a.limit a.sdk) a.raw
  let p := v.field "params"
  guard ((p.field "name").sameText "change_government")
  let args := p.field "arguments"
  guard (validArgs spec_change_government args)
  let .text s := args.field "government_type" | none
  return s

def Requested (a : Input) (name : String) :=
  ∃ s v, a.raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = a.raw ∧ Document a.limit s v ∧
    Everywhere v ∧ Envelope v ∧ a.sdk s = some (original v) ∧
    (v.field "params").field "name" = .text "change_government" ∧
    (v.field "params").field "arguments" = .object [("government_type",.text name)]

theorem governmentInput (a : Input) (name : String) :
    parseGovernment a = some name ↔ Requested a name := by
  have text (v : Value) : v.sameText "change_government" = true ↔ v = .text "change_government" := by
    cases v <;> simp [Value.sameText]
  simp only [parseGovernment,Bind.bind,Option.bind_eq_some_iff,textToTool,Requested]
  constructor
  · rintro ⟨v,⟨s,lf,bytes,doc,clean,env,sdk⟩,_,guard1,_,guard2,rest⟩
    simp [guard,text,governmentArgument] at guard1 guard2
    obtain ⟨n,eq⟩ := guard2
    rw [eq] at rest
    change some n = some name at rest
    cases rest
    exact ⟨s,v,lf,bytes,doc,clean,env,sdk,guard1,eq⟩
  · rintro ⟨s,v,lf,bytes,doc,clean,env,sdk,tool,args⟩
    refine ⟨v,⟨s,lf,bytes,doc,clean,env,sdk⟩,(),?_,(),?_,?_⟩
    · simp [guard,text,tool]
    · simp [guard,governmentArgument,args]
    · rw [args]; rfl

def governmentOutcome (a : Input) (i : Intent) (r : Ticket) (busy : Option Bool) (x : Facts) :=
  if parseGovernment a == some i.target && i.operation == "change_government" &&
    authentic i r busy && x.request == r.target && x.noop == r.noop then
      (readback x).map status
  else none

theorem requestedGovernmentEffective (a : Input) (i : Intent) (r : Ticket)
    (busy : Option Bool) (x : Facts) :
    governmentOutcome a i r busy x = some "confirmed" ↔
      Requested a i.target ∧ i.operation = "change_government" ∧ Matches i r busy ∧
      x.request = i.target ∧ x.noop = r.noop ∧ BoundTarget x ∧
      x.current = x.index ∧ x.name = i.target ∧ x.first = some false ∧ Considered x := by
  unfold governmentOutcome
  split
  · rw [confirmedEffective]
    simp_all [authenticExact,governmentInput,Matches,BoundTarget] <;> grind
  · simp_all [authenticExact,governmentInput,Matches] <;> grind

end Runtime.Choices
