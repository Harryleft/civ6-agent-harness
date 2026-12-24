import Keywords

namespace Runtime.ForwardArgs
open Runtime.Business Runtime.Data Runtime.Keywords

def reads : Expr → Option String
  | .input k | .upper k | .parsed k => some k
  | _ => none

def ready (r : Forward) (ps : List Param) :=
  proper ps && r.2.2.all (fun x => (reads x.2).all (ps.map Param.key).contains)

-- Each extracted expression that reads an input refers to a declared
-- parameter of its own tool. Compile-time literals and journal handles
-- have separate sources.
set_option maxRecDepth 8192 in
set_option maxHeartbeats 9000000 in
theorem forwardReferences :
    forwarded.all (fun r => (signatures.lookup r.1).any (ready r)) = true := by decide +kernel

def input (xs : Args) (k : String) := (xs.lookup k).getD Value.null

def expected (ps : List Param) (xs : Args) (k : String) :=
  match xs.lookup k with
  | some v => v
  | none => (((ps.map fun (p : Param) => (p.key,p.fallback)).lookup k).join).getD .null

theorem originalOrDefault (ps : List Param) (xs ys : Args)
    (safe : proper ps = true) (success : bind ps xs = some ys)
    (k : String) (mem : k ∈ ps.map Param.key) :
    input ys k = expected ps xs k := by
  obtain ⟨p,member,rfl⟩ := List.mem_map.mp mem
  have unique : (ps.map Param.key).Nodup := by
    simp only [proper,Bool.and_eq_true,decide_eq_true_eq] at safe
    exact safe.1.1
  have deflt : ((ps.map fun q => (q.key,q.fallback)).lookup p.key) = some p.fallback := by
    exact suppliedExact _ p.key _ (by simpa [List.map_map,Function.comp_def] using unique)
      (List.mem_map.mpr ⟨p,member,rfl⟩)
  obtain ⟨_,_,all⟩ := (callExact ps xs).mp (by simp [success])
  obtain ⟨v,src,ok⟩ := all p member
  obtain ⟨keys,values⟩ := bindingExact ps xs ys success
  have h := suppliedExact ys p.key v (keys ▸ unique)
    ((values p.key v).mpr ⟨p,member,rfl,src,ok⟩)
  rcases src with given|⟨absent,default⟩
  · simp [input,h,expected,given]
  · simp [input,h,expected,absent,deflt,default]

theorem boundForward (r : Forward) (row : r ∈ forwarded) (xs ys : Args)
    (ps : List Param) (schema : signatures.lookup r.1 = some ps)
    (success : bind ps xs = some ys)
    (literal : String → Value) (upper parse : Value → Value) (journal : Value) :
    r ∈ intended ∧
    interpret (materialize (input ys) literal upper parse journal) r =
      interpret (materialize (expected ps xs) literal upper parse journal) r := by
  have correct : forwarded = intended := by rfl
  have ok := List.all_eq_true.mp forwardReferences r row
  simp only [schema,Option.any_some,ready,Bool.and_eq_true,List.all_eq_true] at ok
  refine ⟨correct ▸ row,?_⟩
  unfold interpret
  congr 2
  apply List.map_congr_left
  intro pair mem
  have readsKey := ok.2 pair mem
  obtain ⟨name,expr⟩ := pair
  cases expr <;> simp [reads,materialize] at readsKey ⊢
  all_goals rw [originalOrDefault ps xs ys ok.1 success _ (List.mem_map.mpr readsKey)]

end Runtime.ForwardArgs
