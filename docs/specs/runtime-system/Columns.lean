import Rows

namespace Runtime.Columns
open Runtime.Data Runtime.Ingress

theorem decodedColumn (x : Cells) (name : String) (v : Value) :
    x.decoded name = some v ↔
      (x.sql name).isText = true ∧ x.tree name = some v ∧ Everywhere v := by
  cases t : (x.sql name).isText <;> simp [Cells.decoded,t,parsedExact]

def WellFormed (x : Cells) :=
    (∀ k ∈ ["id","epoch","session","tool","arguments"], k ∈ x.names) ∧
    ("skip_units" ∈ x.names ↔ "skip_results" ∈ x.names) ∧
    (∃ n : Int, x.sql "id" = .integer n ∧ 1 ≤ n) ∧
    (∃ n : Int, x.sql "epoch" = .integer n ∧ 1 ≤ n) ∧
    (x.sql "session").isText = true ∧ (x.sql "tool").isText = true

theorem headerExact (x : Cells) : header x = true ↔ WellFormed x := by
  simp [header,WellFormed,Cells.has,positiveExact]
  grind

theorem optionalIds (x : Cells) (out : List (String × Value)) :
    ids x = some out ↔
      (∀ k ∈ ["client_request_id","action_request_id"], x.present k → (x.sql k).isText = true) ∧
      out = (["client_request_id","action_request_id"].filter x.present).map (fun s => (s,x.sql s)) := by
  unfold ids
  simp only
  split <;> simp_all <;> grind

theorem confirmationsExact (x : Cells) (base result : List (String × Value)) :
    confirm x base = some result ↔
      (x.present "confirmation_client_request_ids" = false ∧ result = base) ∨
      (x.present "confirmation_client_request_ids" = true ∧
       ∃ v, x.decoded "confirmation_client_request_ids" = some v ∧
        result = base ++ [("confirmation_client_request_ids",v)] ∧ SafeTokens (.object result)) := by
  unfold confirm
  simp only
  split
  · simp_all
    grind
  · simp [Option.bind_eq_some_iff,safeOwnersExact]
    grind

def Complete (x : Cells) (u r : Value) : Prop :=
  (x.sql "tool").sameText "skip_remaining_units" = true ∧ u.isArray = true ∧
    (∀ n ∈ u.items, ∃ i : Int, n = .integer i ∧ 0 ≤ i) ∧ r.isArray = true ∧
    Skip.Verified (u.items.map fun n => n.number.toNat) r.items

theorem storedPrefix (x : Cells) (out : List (String × Value)) :
    progress x = some out ↔
    ((x.present "skip_units" = false ∧ x.present "skip_results" = false) ∧ out = []) ∨
    ((x.present "skip_units" = true ∨ x.present "skip_results" = true) ∧
     ∃ u r, x.decoded "skip_units" = some u ∧ x.decoded "skip_results" = some r ∧
       Complete x u r ∧ out = [("skip_progress", .object [("candidates",u),
        ("completed_units", .array (u.items.take r.items.length)),("results",r)])]) := by
  unfold progress
  split
  · simp_all
  · simp [Option.bind_eq_some_iff,Complete,Skip.prefixChecked,positiveExact]
    grind

theorem requestExact (x : Cells) (v : Value) :
    request x = some v ↔
    WellFormed x ∧ ∃ args names base tail, x.decoded "arguments" = some args ∧ args.isObject = true ∧
      ids x = some names ∧ confirm x (basic x args ++ names) = some base ∧ progress x = some tail ∧
      v = .object (base ++ tail) := by
  unfold request
  cases h : header x <;> simp [← headerExact,h,Option.bind_eq_some_iff]
  grind

theorem fieldsExact (x : Cells) (v : Value) (ok : request x = some v) :
    key v = x.sql "id" ∧ v.field "controller_epoch" = x.sql "epoch" ∧
    v.field "session_id" = x.sql "session" ∧ v.field "tool" = x.sql "tool" ∧
    v.field "state" = (if "state" ∈ x.names then x.sql "state" else .text "unknown") ∧
    x.tree "arguments" = some (v.field "arguments") ∧ Everywhere (v.field "arguments") ∧
    (v.field "arguments").isObject = true := by
  obtain ⟨_,args,names,base,tail,read,obj,_,conf,_,rfl⟩ := (requestExact x v).mp ok
  have pair := ((decodedColumn x _ _).mp read).2
  rcases (confirmationsExact _ _ _).mp conf with ⟨_,rfl⟩ | ⟨_,_,_,rfl,_⟩ <;>
    simp [basic,Value.field,key,Cells.has,List.lookup_cons,pair,obj]

def SourceRow (x : Cells) (v : Value) : Prop :=
  request x = some v ∧
  (v.field "state" = .text "recorded" ∨ v.field "state" = .text "submitting" ∨
   v.field "state" = .text "unknown")

theorem cursorStep (prev : Int) (x : Cells) (xs : List Cells) (vs : List Value) :
    cursor prev (x::xs) = some vs ↔
    ∃ v rest, vs = v :: rest ∧ SourceRow x v ∧ prev < (key v).number ∧
      cursor (key v).number xs = some rest := by
  have live (v : Value) : activeState v = true ↔
      (v.field "state" = .text "recorded" ∨ v.field "state" = .text "submitting" ∨
       v.field "state" = .text "unknown") := by
    unfold activeState
    cases v.field "state" <;> simp [Value.sameText]
  simp [cursor,Option.bind_eq_some_iff,SourceRow,live]
  grind

def Aligned : List Cells → List Value → Prop
  | [], [] => True
  | x::xs, v::vs => SourceRow x v ∧ Aligned xs vs
  | _, _ => False

theorem cursorExact (prev : Int) (xs : List Cells) (vs : List Value) :
    cursor prev xs = some vs ↔
    Aligned xs vs ∧
      (prev :: vs.map (fun v => (key v).number)).Pairwise (· < ·) := by
  induction xs generalizing prev vs with
  | nil => cases vs <;> simp [cursor,Aligned]
  | cons x xs ih =>
    rw [cursorStep]
    cases vs with
    | nil => simp [Aligned]
    | cons v rest =>
      simp [ih,Aligned]
      grind

theorem distinctKeys (xs : List Cells) (vs : List Value) (ok : cursor 0 xs = some vs) :
    (vs.map (fun v => (key v).number)).Nodup := by
  have hs := (List.pairwise_cons.mp ((cursorExact _ _ _).mp ok).2).2
  apply hs.imp
  intro a b h
  omega

theorem indexUnique (seen keys result : List Nat) (initial : seen.Nodup)
    (ok : indexed seen keys = some result) :
    result.Nodup ∧ result = keys.reverse ++ seen ∧ 0 ∉ keys := by
  induction keys generalizing seen with
  | nil => simp [indexed] at ok; simp [← ok,initial]
  | cons k ks ih =>
    rw [indexed] at ok
    split at ok
    · contradiction
    · rename_i h
      simp at h
      obtain ⟨valid,eq,positive⟩ := ih (k::seen) (by simp [h,initial]) ok
      exact ⟨valid,by simp [eq],by simp [positive,Ne.symm h.1]⟩

theorem storedAction (x : Cells) (v : Value) (ok : request x = some v) :
    v.field "action_request_id" = (if x.present "action_request_id" then x.sql "action_request_id" else .null) := by
  obtain ⟨_,args,names,base,tail,_,_,tokensOK,conf,skip,rfl⟩ := (requestExact x v).mp ok
  rw [(optionalIds _ _).mp tokensOK |>.2] at conf
  have absent : tail.lookup "action_request_id" = none := by
    rcases (storedPrefix _ _).mp skip with ⟨_,rfl⟩|⟨_,_,_,_,_,_,rfl⟩ <;> rfl
  rcases (confirmationsExact _ _ _).mp conf with ⟨_,rfl⟩ | ⟨_,_,_,rfl,_⟩ <;>
    cases a : x.present "action_request_id" <;> cases b : x.present "client_request_id" <;>
      simp [basic,Value.field,List.lookup_cons,a,b,absent]

theorem rowOrigin (prev : Int) (xs : List Cells) (vs : List Value) (v : Value)
    (ok : cursor prev xs = some vs) (mem : v ∈ vs) : ∃ x ∈ xs, request x = some v := by
  induction xs generalizing prev vs with
  | nil => cases vs <;> simp_all [cursor]
  | cons x xs ih =>
    obtain ⟨w,rest,rfl,source,_,tail⟩ := (cursorStep _ _ _ _).mp ok
    rcases List.mem_cons.mp mem with rfl | later
    · exact ⟨x,by simp,source.1⟩
    · obtain ⟨y,hy,eq⟩ := ih _ _ tail later
      exact ⟨y,List.mem_cons_of_mem _ hy,eq⟩

end Runtime.Columns
