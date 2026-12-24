import Formals

namespace Runtime.Keywords
open Runtime.Data Runtime.Ingress Runtime.Project

-- An argument comes either from the caller or from the default for that
-- exact parameter. An explicit JSON null is never a missing keyword.
def Source (p : Param) (xs : Args) (v : Value) : Prop :=
  xs.lookup p.key = some v ∨ (xs.lookup p.key = none ∧ p.fallback = some v)

def Valid (ps : List Param) (xs : Args) : Prop :=
  (xs.map Prod.fst).Nodup ∧
  (∀ x ∈ xs, ∃ p ∈ ps, p.key = x.1) ∧
  ∀ p ∈ ps, ∃ v, Source p xs v ∧ p.shape.accepts v = true

theorem selectExact (p : Param) (xs : Args) (v : Value) :
    select p xs = some v ↔ Source p xs v := by
  cases h : xs.lookup p.key <;> simp [select,Source,h]

theorem acceptedExact (ps : List Param) (xs : Args) :
    accepted ps xs = true ↔ Valid ps xs := by
  have any (p : Param) : (select p xs).any p.shape.accepts = true ↔
      ∃ v, Source p xs v ∧ p.shape.accepts v = true := by
    simp only [← selectExact]
    cases h : select p xs <;> simp
  simp [accepted,Valid,keysExact,any,List.mem_map,and_assoc]

theorem callExact (ps : List Param) (xs : Args) :
    (bind ps xs).isSome = true ↔ Valid ps xs := by
  simp [bind,acceptedExact]

theorem bindingExact (ps : List Param) (xs ys : Args) (success : bind ps xs = some ys) :
    ys.map Prod.fst = ps.map Param.key ∧
    ∀ k v, (k,v) ∈ ys ↔ ∃ p ∈ ps, p.key = k ∧ Source p xs v ∧ p.shape.accepts v = true := by
  unfold bind at success
  split at success
  · rename_i h
    obtain ⟨_,_,all⟩ := (acceptedExact ..).mp h
    cases success
    constructor
    · simp [List.map_map,Function.comp_def]
    intro k v
    rw [List.mem_map]
    constructor
    · rintro ⟨p,mem,e⟩
      obtain ⟨a,src,ok⟩ := all p mem
      simp only [(selectExact ..).mpr src,Option.getD_some,Prod.mk.injEq] at e
      exact ⟨p,mem,e.1,e.2 ▸ src,e.2 ▸ ok⟩
    · rintro ⟨p,mem,rfl,src,_⟩
      exact ⟨p,mem,by simp [(selectExact ..).mpr src]⟩
  · contradiction

theorem suppliedExact {α : Type} (xs : List (String × α)) (k : String) (v : α)
    (unique : (xs.map Prod.fst).Nodup) (mem : (k,v) ∈ xs) : xs.lookup k = some v := by
  induction xs with
  | nil => contradiction
  | cons f xs ih =>
    obtain ⟨a,b⟩ := f
    simp only [List.map_cons,List.nodup_cons] at unique
    rcases List.mem_cons.mp mem with eq|tail
    · cases eq; simp
    · have ne : k ≠ a := by
        rintro rfl
        exact unique.1 (List.mem_map.mpr ⟨(k,v),tail,rfl⟩)
      simp [List.lookup,beq_eq_false_iff_ne.mpr ne,ih unique.2 tail]

theorem noDroppedKeyword (ps : List Param) (xs ys : Args) (success : bind ps xs = some ys)
    (k : String) (v : Value) (mem : (k,v) ∈ xs) : (k,v) ∈ ys := by
  obtain ⟨unique,known,all⟩ := (callExact ps xs).mp (by simp [success])
  obtain ⟨p,member,eq⟩ := known (k,v) mem
  change p.key = k at eq
  obtain ⟨b,source,ok⟩ := all p member
  have lookup := suppliedExact xs k v unique mem
  have same : b = v := by symm; simpa [Source,eq,lookup] using source
  exact (bindingExact ps xs ys success).2 k v |>.mpr ⟨p,member,eq,same ▸ source,same ▸ ok⟩

theorem integerShape (v : Value) (lo hi : Option Int) :
    (Shape.integer lo hi).accepts v = true ↔
      ∃ i, v = .integer i ∧ (∀ a ∈ lo, a ≤ i) ∧ (∀ b ∈ hi, i ≤ b) := by
  cases v <;> cases lo <;> cases hi <;> simp [Shape.accepts]

theorem arrayShape (v : Value) (inner : Shape) :
    (Shape.array inner).accepts v = true ↔
      ∃ xs, v = .array xs ∧ ∀ x ∈ xs, inner.accepts x = true := by
  cases v <;> simp [Shape.accepts,Value.isArray,Value.items]

theorem saveNameAsText (name : String) :
    bind spec_restart_and_load [("save_name",.text name)] = some [("save_name",.text name)] := by
  simp [bind,spec_restart_and_load,accepted,keysExact,select,Shape.accepts,Value.isNull]

theorem badChildStopsAll (cs : List Child) (c : Child) (member : c ∈ cs) (bad : childOK c = false) :
    preflight cs = [] := by
  have notAll : cs.all childOK = false := by
    exact Bool.eq_false_iff.mpr fun h => by simpa [bad] using List.all_eq_true.mp h c member
  simp [preflight,notAll]

theorem preflightExact (cs : List Child) :
    preflight cs ≠ [] ↔ (1 ≤ cs.length ∧ cs.length ≤ 20) ∧
      (∀ c ∈ cs, c.envelope = true ∧ c.name ∈ permittedChildren ∧ c.installed = true ∧
        (∃ ps, signatures.lookup c.name = some ps ∧ Valid ps c.args) ∧ c.domain = true) := by
  have h (c : Child) :
      (signatures.lookup c.name).any (fun ps => accepted ps c.args) = true ↔
        ∃ ps, signatures.lookup c.name = some ps ∧ Valid ps c.args := by
    cases e : signatures.lookup c.name <;> simp [acceptedExact]
  have nonempty : 1 ≤ cs.length → cs ≠ [] := by rintro h rfl; simp at h
  simp [preflight,childOK,h,and_assoc]
  grind


def proper (ps : List Param) :=
  decide (ps.map Param.key).Nodup && !(ps.map Param.key).contains "ctx" &&
    ps.all (fun p => p.fallback.all p.shape.accepts)

set_option maxRecDepth 8192 in
set_option maxHeartbeats 3000000 in
theorem keywordCatalog : formalsByEntry.map Prod.fst = entries.map Contract.name := by rfl

set_option maxRecDepth 8192 in
set_option maxHeartbeats 6000000 in
theorem signatureSafe : formalsByEntry.all (fun f => proper f.2) = true := by decide +kernel

theorem allKeywordCalls (c : Contract) (member : c ∈ entries) :
    ∃ ps, (c.name,ps) ∈ formalsByEntry ∧ proper ps = true ∧
      ∀ xs ys, bind ps xs = some ys →
        ys.map Prod.fst = ps.map Param.key ∧ ∀ k v, (k,v) ∈ xs → (k,v) ∈ ys := by
  have existsRow : c.name ∈ formalsByEntry.map Prod.fst := by
    rw [keywordCatalog]
    exact List.mem_map.mpr ⟨c,member,rfl⟩
  obtain ⟨⟨name,ps⟩,mem,eq⟩ := List.mem_map.mp existsRow
  change name = c.name at eq
  subst name
  exact ⟨ps,mem,List.all_eq_true.mp signatureSafe _ mem,fun xs ys h =>
    ⟨(bindingExact ps xs ys h).1,noDroppedKeyword ps xs ys h⟩⟩

theorem ackSingleton (xs : Args) (h : accepted spec_ack_runtime_result xs = true) :
    ∃ a, xs = [("receipt_id",a)] := by
  obtain ⟨unique,known,_⟩ := (acceptedExact ..).mp h
  simp [spec_ack_runtime_result] at known
  cases xs with
  | nil => simp [accepted,spec_ack_runtime_result,select] at h
  | cons x xs =>
    obtain ⟨k,v⟩ := x
    have first : "receipt_id" = k := known k v (by simp)
    subst k
    cases xs with
    | nil => exact ⟨v,rfl⟩
    | cons y ys =>
      have second : "receipt_id" = y.1 := known y.1 y.2 (by simp)
      simp [← second] at unique

theorem ackOneValue (v : Value) :
    accepted spec_ack_runtime_result [("receipt_id",v)] = true ↔
    ∃ i, v = .integer i ∧ 1 ≤ i ∧ i ≤ 9223372036854775807 := by
  simp [accepted,keysExact,spec_ack_runtime_result,select,integerShape]

theorem ackArguments (v : Value) :
    validArgs spec_ack_runtime_result v = true ↔
    ∃ i, v = .object [("receipt_id",.integer i)] ∧ 1 ≤ i ∧ i ≤ 9223372036854775807 := by
  constructor
  · intro ok
    cases v <;> simp [validArgs,Value.isObject,fields] at ok
    obtain ⟨a,rfl⟩ := ackSingleton _ ok
    obtain ⟨i,rfl,lo,hi⟩ := (ackOneValue a).mp ok
    exact ⟨i,rfl,lo,hi⟩
  · rintro ⟨i,rfl,lo,hi⟩
    simp [validArgs,Value.isObject,fields,ackOneValue,lo,hi]

end Runtime.Keywords
