import JsonTree

namespace Runtime.Entry
open Runtime.Json Runtime.Data Runtime.Keywords Runtime.Project Runtime.Bridge Runtime.Ingress Runtime.Admission

-- Keep the host's Unicode version explicit. Both sides take the same public
-- str.upper and str.lower functions. The test corpus uses ASCII selectors.
structure CaseOps where
  upper : String → String
  lower : String → String

def textArg (args : Args) (k : String) : String :=
  match args.lookup k with
  | some (.text value) => value
  | _ => ""

def selectEntry (ops : CaseOps) (tool : String) (args : Args) : String :=
  let action := textArg args "action"
  let lower := ops.lower action
  let family := tool ++ "/"
  match tool with
  | "unit_action" => family ++ lower
  | "city_action" => family ++ action
  | "set_research" => family ++ ops.lower (textArg args "category")
  | "propose_trade" => family ++ textArg args "mode"
  | "send_diplomatic_action" =>
    family ++ if ops.upper action == "OPEN_BORDERS" then "OPEN_BORDERS" else "direct"
  | "purchase_item" | "set_city_production" => family ++ ops.upper (textArg args "item_type")
  | "respond_to_trade" => family ++ if (args.lookup "accept").any (·.isFlag true) then "accept" else "reject"
  | "spy_action" =>
    family ++ if lower.startsWith "escape:" then "escape" else if lower == "travel" then "travel" else "mission"
  | _ => tool

def Selected (ops : CaseOps) (tool : String) (args : Args) (id : String) : Prop :=
  let action := textArg args "action"
  match tool with
  | "unit_action" => id = "unit_action/" ++ ops.lower action
  | "city_action" => id = "city_action/" ++ action
  | "set_research" => id = "set_research/" ++ ops.lower (textArg args "category")
  | "propose_trade" => id = "propose_trade/" ++ textArg args "mode"
  | "send_diplomatic_action" =>
    (ops.upper action = "OPEN_BORDERS" ∧ id = "send_diplomatic_action/OPEN_BORDERS") ∨
    (ops.upper action ≠ "OPEN_BORDERS" ∧ id = "send_diplomatic_action/direct")
  | "purchase_item" => id = "purchase_item/" ++ ops.upper (textArg args "item_type")
  | "set_city_production" => id = "set_city_production/" ++ ops.upper (textArg args "item_type")
  | "respond_to_trade" =>
    (args.lookup "accept" = some (.flag true) ∧ id = "respond_to_trade/accept") ∨
    (args.lookup "accept" ≠ some (.flag true) ∧ id = "respond_to_trade/reject")
  | "spy_action" =>
    ((ops.lower action).startsWith "escape:" ∧ id = "spy_action/escape") ∨
    ((ops.lower action).startsWith "escape:" = false ∧
      ((ops.lower action = "travel" ∧ id = "spy_action/travel") ∨
       (ops.lower action ≠ "travel" ∧ id = "spy_action/mission")))
  | _ => id = tool

theorem selectorExact (ops : CaseOps) (tool : String) (args : Args) (id : String) :
    selectEntry ops tool args = id ↔ Selected ops tool args id := by
  have flag : (args.lookup "accept").any (·.isFlag true) = true ↔ args.lookup "accept" = some (.flag true) := by
    cases args.lookup "accept" with
    | none => simp
    | some v => simp [isFlagExact]
  simp only [selectEntry,Selected]
  split <;> try exact eq_comm
  all_goals repeat' split
  all_goals simp_all <;> grind

def OrderedArgs (xs : Args) : List Param → Args → Prop
  | [], [] => True
  | p :: ps, y :: ys => y.1 = p.key ∧ Source p xs y.2 ∧ p.shape.accepts y.2 ∧ OrderedArgs xs ps ys
  | _, _ => False

theorem fieldOrder (xs : Args) (ps : List Param) (ys : Args)
    (valid : ∀ p ∈ ps, ∃ v, Source p xs v ∧ p.shape.accepts v = true) :
    ps.map (fun p => (p.key,(select p xs).getD .null)) = ys ↔ OrderedArgs xs ps ys := by
  induction ps generalizing ys with
  | nil => cases ys <;> simp [OrderedArgs]
  | cons p ps ih =>
    obtain ⟨v,source,ok⟩ := valid p (by simp)
    have eq := (selectExact ..).mpr source
    have rest := fun zs => ih zs (fun q h => valid q (by simp [h]))
    cases ys with
    | nil => simp [OrderedArgs]
    | cons y ys =>
      obtain ⟨k,w⟩ := y
      simp [OrderedArgs,eq,rest,← selectExact]
      grind

theorem bindFields (xs ys : Args) (ps : List Param) :
    bind ps xs = some ys ↔ Valid ps xs ∧ OrderedArgs xs ps ys := by
  unfold Keywords.bind
  split
  · rename_i good
    have valid := (acceptedExact ..).mp good
    simp only [valid,true_and,Option.some.injEq,fieldOrder xs ps ys valid.2.2]
  · rename_i bad
    simp [← acceptedExact,bad]

structure Input where
  raw : ByteArray
  limit : Nat
  sdk : String → Option View
  cases : CaseOps

def enter (i : Input) (c : Contract) (ps : List Param) (x : AtBoundary) : Option (Args × Decision) := do
  let v ← dispatch (codec i.limit i.sdk) i.raw
  guard ((original v).name.sameText (publicName c))
  let .object xs := (original v).args | none
  let ys ← bind ps xs
  guard (selectEntry i.cases (publicName c) ys == c.name)
  return (ys,Admission.observed c x)

def AtEntry (i : Input) (c : Contract) (ps : List Param) (x : AtBoundary) (ys : Args) (d : Decision) :=
  ∃ s v xs, i.raw.data.toList.getLast? = some 10 ∧ s.toUTF8 = i.raw ∧ Document i.limit s v ∧
    Everywhere v ∧ Envelope v ∧ i.sdk s = some (original v) ∧
    (original v).name = .text (publicName c) ∧ (original v).args = .object xs ∧
    Valid ps xs ∧ OrderedArgs xs ps ys ∧ Selected i.cases (publicName c) ys c.name ∧ d = Admission.expected c x

theorem entryDecision (i : Input) (c : Contract) (member : c ∈ entries)
    (ps : List Param) (x : AtBoundary) (ys : Args) (d : Decision) :
    enter i c ps x = some (ys,d) ↔ AtEntry i c ps x ys d := by
  have text (v : Value) : v.sameText (publicName c) = true ↔ v = .text (publicName c) := by
    cases v <;> simp [Value.sameText]
  simp only [enter,Bind.bind,Option.bind_eq_some_iff,textToTool,AtEntry,decisionExact c member]
  constructor
  · rintro ⟨v,⟨s,lf,bytes,doc,clean,env,sdk⟩,_,name,rest⟩
    simp [guard,text] at name
    cases eq : (original v).args <;> simp [eq,guard,Option.bind_eq_some_iff,bindFields] at rest
    obtain ⟨zs,⟨valid,fields⟩,sel,rfl,rfl⟩ := rest
    exact ⟨s,v,_,lf,bytes,doc,clean,env,sdk,name,eq,valid,fields,(selectorExact ..).mp sel,rfl⟩
  · rintro ⟨s,v,xs,lf,bytes,doc,clean,env,sdk,name,args,valid,fields,sel,rfl⟩
    refine ⟨v,⟨s,lf,bytes,doc,clean,env,sdk⟩,(),by simp [guard,text,name],?_⟩
    rw [args]
    rw [← selectorExact] at sel
    simp [(bindFields ..).mpr ⟨valid,fields⟩,guard,sel]

theorem catalogEntryDecision (c : Contract) (member : c ∈ entries) :
    ∃ ps, (c.name,ps) ∈ formalsByEntry ∧ proper ps = true ∧
      ∀ i x ys d, enter i c ps x = some (ys,d) ↔ AtEntry i c ps x ys d := by
  obtain ⟨ps,row,safe,_⟩ := allKeywordCalls c member
  exact ⟨ps,row,safe,fun i => entryDecision i c member ps⟩

end Runtime.Entry
