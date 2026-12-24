import Keywords

namespace Runtime.BatchInput
open Runtime.Data Runtime.Ingress Runtime.Keywords

-- A tool may be absent from the live controller even if registered.
-- Additional business checks receive the unmodified argument object.
structure Controller where
  installed : String → Bool
  domain : String → Args → Bool

def parameters (v : Value) :=
  if v.has "arguments" then v.field "arguments" else Value.object []

def tool (v : Value) :=
  match v.field "tool" with
  | .text s => s
  | _ => ""

def decode (r : Controller) (v : Value) : Child :=
  let name := tool v
  let args := fields (parameters v)
  let keys := (fields v).all fun p => p.1 == "tool" || p.1 == "arguments"
  ⟨name,args,v.isObject && keys && (v.field "tool").isText && (parameters v).isObject,
    r.installed name,r.domain name args⟩

def Admissible (r : Controller) (v : Value) : Prop :=
  v.isObject = true ∧ (∀ x ∈ fields v, x.1 = "tool" ∨ x.1 = "arguments") ∧
    ∃ name args, v.field "tool" = .text name ∧ parameters v = .object args ∧
      name ∈ permittedChildren ∧ r.installed name = true ∧
      (∃ ps, signatures.lookup name = some ps ∧ Valid ps args) ∧ r.domain name args = true

theorem decodedChild (r : Controller) (v : Value) :
    childOK (decode r v) = true ↔ Admissible r v := by
  have selected (name : String) (args : Args) :
      (signatures.lookup name).any (fun ps => accepted ps args) = true ↔
        ∃ ps, signatures.lookup name = some ps ∧ Valid ps args := by
    cases e : signatures.lookup name <;> simp [acceptedExact]
  unfold Admissible childOK decode tool
  cases v.field "tool" <;> simp [Value.isText,selected,and_assoc]
  cases parameters v <;> simp [Value.isObject,fields]

def plan (r : Controller) (raw : Option Value) : List Child :=
  match parse raw with
  | some (.array vs) => preflight (vs.map (decode r))
  | _ => []

def WellFormed (r : Controller) (vs : List Value) : Prop :=
  Everywhere (.array vs) ∧ 1 ≤ vs.length ∧ vs.length ≤ 20 ∧ ∀ v ∈ vs, Admissible r v

theorem arrayPlan (r : Controller) (vs : List Value) :
    plan r (some (.array vs)) ≠ [] ↔ WellFormed r vs := by
  have nonempty : 1 ≤ vs.length → vs ≠ [] := by rintro h rfl; simp at h
  by_cases clean : Everywhere (.array vs)
  · simp [plan,parse,acceptClean _ clean,preflight,WellFormed,clean,decodedChild,and_assoc]
    grind
  · have h := mt (nestedExact _).mp clean
    simp [plan,parse,h,WellFormed,clean]

theorem planExact (r : Controller) (raw : Option Value) :
    plan r raw ≠ [] ↔ ∃ vs, raw = some (.array vs) ∧ WellFormed r vs := by
  cases raw with
  | none => simp [plan,parse]
  | some v =>
    cases v <;> try simp only [arrayPlan,Option.some.injEq,Value.array.injEq]
    all_goals simp [plan,parse] <;> split <;> simp

theorem planIdentity (r : Controller) (vs : List Value) (ok : WellFormed r vs) :
    plan r (some (.array vs)) = vs.map (decode r) := by
  have valid := (arrayPlan r vs).mpr ok
  have raw := (parsedExact (some (.array vs)) (.array vs)).mpr ⟨rfl,ok.1⟩
  simp only [plan,raw,preflight] at valid ⊢
  split <;> simp_all

-- Outcomes are indexed by position. Two identical calls may get
-- different replies, exceptions, receipts or cancellations.
structure Execution where
  encode : Args → String
  outcome : Nat → Runtime.Effects.Child

def command (e : Execution) (c : Child) := (c.name,e.encode c.args)

def schedule (e : Execution) (cs : List Child) : List Runtime.Effects.Child :=
  cs.mapIdx fun i c => { e.outcome i with command := command e c }

def run (r : Controller) (e : Execution) (raw : Option Value) :=
  Runtime.Effects.batch [] (schedule e (plan r raw))

theorem rejectedNoCalls (r : Controller) (e : Execution) (raw : Option Value)
    (bad : ¬ ∃ vs, raw = some (.array vs) ∧ WellFormed r vs) :
    (run r e raw).calls = [] ∧ (run r e raw).records = [] := by
  have h : plan r raw = [] := by
    exact Classical.byContradiction fun hn => bad ((planExact r raw).mp hn)
  simp [run,h,schedule,Runtime.Effects.batch]

open Runtime.Effects in
theorem callsPrefix (cs : List Runtime.Effects.Child) (acc : List (String × String × Bool)) :
    (batch acc cs).calls <+: cs.map Runtime.Effects.Child.command := by
  induction cs generalizing acc with
  | nil => simp [batch]
  | cons x xs ih =>
    simp only [batch,List.map_cons]
    split
    · exact ⟨_,rfl⟩
    split
    · exact ⟨_,rfl⟩
    split
    · exact ⟨_,rfl⟩
    split
    · exact ⟨_,rfl⟩
    obtain ⟨tail,eq⟩ := ih (acc ++ [x.record])
    exact ⟨tail,congrArg (List.cons x.command) eq⟩

theorem originalPrefix (r : Controller) (e : Execution) (vs : List Value) (ok : WellFormed r vs) :
    (run r e (some (.array vs))).calls <+:
      vs.map (fun v => (tool v,e.encode (fields (parameters v)))) := by
  unfold run
  rw [planIdentity r vs ok]
  have h := callsPrefix (schedule e (vs.map (decode r))) []
  have keys : (schedule e (vs.map (decode r))).map Runtime.Effects.Child.command =
      vs.map (fun v => (tool v,e.encode (fields (parameters v)))) := by
    apply List.ext_getElem
    · simp [schedule]
    · intro i hi hj
      simp [schedule,command,decode]
  rw [keys] at h
  exact h

end Runtime.BatchInput
