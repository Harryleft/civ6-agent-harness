import Frames
namespace Runtime.Transport

-- This specification uses a prefix decomposition, not a second stream loop.
def emits (f : Msg) := f.output && !f.sentinel
def middle (f : Msg) := f.error = false ∧ f.done = false

theorem streamExact (xs : List Msg) (acc result : List String) :
    collect acc xs = some result ↔
    ∃ pre last post, xs = pre ++ last :: post ∧ (∀ f ∈ pre, middle f) ∧
      last.error = false ∧ last.done = true ∧
      result = acc ++ (pre.filter emits).map Msg.value := by
  induction xs generalizing acc with
  | nil => simp [collect]
  | cons f xs ih =>
    constructor
    · intro h
      rw [collect] at h
      cases err : f.error with
      | true => simp [err] at h
      | false =>
        cases done : f.done with
        | true =>
          exact ⟨[], f, xs, rfl, by simp, err, done, by simpa [err,done] using h.symm⟩
        | false =>
          simp only [err,done,Bool.false_eq_true,ite_false] at h
          split at h <;> rename_i keep <;>
            obtain ⟨pre,last,post,eq,clean,noerr,endok,lines⟩ := (ih _).mp h <;>
            refine ⟨f :: pre,last,post,by simp [eq],?_,noerr,endok,?_⟩ <;>
            simp_all [middle, emits]
    · rintro ⟨pre,last,post,eq,clean,err,done,lines⟩
      cases pre with
      | nil =>
        simp only [List.nil_append,List.cons.injEq] at eq
        obtain ⟨rfl,rfl⟩ := eq
        simp [collect,err,done,lines]
      | cons g pre =>
        simp only [List.cons_append,List.cons.injEq] at eq
        obtain ⟨rfl,rfl⟩ := eq
        have h := clean f (by simp)
        have rest := fun y hy => clean y (List.mem_cons_of_mem f hy)
        rw [collect]
        simp only [h.1,h.2,Bool.false_eq_true,ite_false]
        split <;> rename_i keep <;> apply (ih _).mpr <;>
          exact ⟨pre,last,post,rfl,rest,err,done,by simp [lines,emits,keep]⟩

theorem noCompletion (xs : List Msg) (no : ∀ m ∈ xs, m.done = false) :
    collect [] xs = none := by
  cases h : collect [] xs with
  | none => rfl
  | some v =>
    obtain ⟨pre,last,post,rfl,_,_,done,_⟩ := (streamExact ..).mp h
    have := no last (by simp)
    simp [done] at this

#print axioms streamExact
#print axioms noCompletion
end Runtime.Transport
