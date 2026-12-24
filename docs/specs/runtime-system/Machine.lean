import Turn

namespace Runtime.Machine
open Runtime.Lang

-- These expressions are closed over the observed primitive values. "failed"
-- is the exceptional exit of a read. No overloaded equality or metamethods.
inductive Expr where
  | lit (v : V)
  | both (x y : Expr)
  | either (x y : Expr)
  | same (x y : Expr)
  | choose (p yes no : Expr)

def denote (l : Lang) : Expr → V
  | .lit v => v
  | .both x y => both l (denote l x) (denote l y)
  | .either x y => either l (denote l x) (denote l y)
  | .same x y => same (denote l x) (denote l y)
  | .choose p a b => choose l (denote l p) (denote l a) (denote l b)

inductive Frame where
  | test (yes no : Expr)
  | short (whenTrue : Bool) (rhs : Expr)
  | left (rhs : Expr)
  | right (lhs : V)

inductive Control where
  | eval (e : Expr)
  | ret (v : V)

abbrev Config := Control × List Frame

-- Left-to-right evaluation. Only a selected branch enters the machine.
def step (l : Lang) : Config → Config
  | (.eval (.lit v),k) => (.ret v,k)
  | (.eval (.both x y),k) => (.eval x,.short true y :: k)
  | (.eval (.either x y),k) => (.eval x,.short false y :: k)
  | (.eval (.same x y),k) => (.eval x,.left y :: k)
  | (.eval (.choose p a b),k) => (.eval p,.test a b :: k)
  | (.ret v,[]) => (.ret v,[])
  | (.ret v,f :: k) =>
    if v == .failed then (.ret .failed,k) else
    match f with
    | .short b y => if truth l v == b then (.eval y,k) else (.ret v,k)
    | .test a b => (.eval (if truth l v then a else b),k)
    | .left y => (.eval y,.right v :: k)
    | .right u => (.ret (.flag (u == v)),k)

inductive Path (l : Lang) : Config → Config → Prop where
  | refl (a) : Path l a a
  | more {a b} : Path l (step l a) b → Path l a b

theorem concatenate {l : Lang} {a b c : Config} (p : Path l a b) (q : Path l b c) : Path l a c := by
  induction p with
  | refl => exact q
  | more _ ih => exact .more (ih q)

theorem evaluateTerm (l : Lang) (e : Expr) (k : List Frame) :
    Path l (.eval e,k) (.ret (denote l e),k) := by
  induction e generalizing k with
  | lit => exact .more (.refl _)
  | both x y ih rhs =>
    apply Path.more
    apply concatenate (ih (.short true y :: k))
    apply Path.more
    simp only [step,denote,both,choose]
    split
    · exact .refl _
    · cases truth l (denote l x) <;> first | exact .refl _ | exact rhs k
  | either x y ih rhs =>
    apply Path.more
    apply concatenate (ih (.short false y :: k))
    apply Path.more
    simp only [step,denote,either,choose]
    split
    · exact .refl _
    · cases truth l (denote l x) <;> first | exact .refl _ | exact rhs k
  | choose x a b ih yes no =>
    apply Path.more
    apply concatenate (ih (.test a b :: k))
    apply Path.more
    simp only [step,denote,choose]
    split
    · exact .refl _
    · cases truth l (denote l x) <;> first | exact yes k | exact no k
  | same x y ih rhs =>
    apply Path.more
    apply concatenate (ih (.left y :: k))
    apply Path.more
    simp only [step,denote,same]
    split
    · rename_i err
      simp only [err,Bool.true_or,ite_true]
      exact .refl _
    · rename_i ok
      apply concatenate (rhs (.right (denote l x) :: k))
      apply Path.more
      simp only [step,show (denote l x == .failed) = false by simpa using ok,Bool.false_or]
      split <;> exact .refl _

def resume (l : Lang) (v : V) : List Frame → V
  | [] => v
  | f :: k =>
    let w := match f with
      | .test a b => choose l v (denote l a) (denote l b)
      | .short true y => both l v (denote l y)
      | .short false y => either l v (denote l y)
      | .left y => same v (denote l y)
      | .right u => same u v
    resume l w k

def meaning (l : Lang) : Config → V
  | (.eval e,k) => resume l (denote l e) k
  | (.ret v,k) => resume l v k

-- In a reachable right frame the left operand cannot have failed.
-- Enforce that also for arbitrary forged continuations by excluding them.
def Valid (s : Config) := Frame.right .failed ∉ s.2

theorem preservesMeaning (l : Lang) (s : Config) (ok : Valid s) :
    Valid (step l s) ∧ meaning l (step l s) = meaning l s := by
  rcases s with ⟨e,k⟩
  cases e with
  | eval e => cases e <;> simp_all [Valid,step,meaning,denote,resume]
  | ret v =>
    cases k with
    | nil => exact ⟨ok,rfl⟩
    | cons f k =>
      cases f with
      | short b y =>
        cases b <;> cases h : truth l v <;> by_cases bad : v = .failed <;>
          simp_all [Valid,step,meaning,resume,both,either,choose,truth]
      | test a b =>
        cases h : truth l v <;> by_cases bad : v = .failed <;>
          simp_all [Valid,step,meaning,resume,choose,truth]
      | left y | right y =>
        by_cases bad : v = .failed <;> simp_all [Valid,step,meaning,resume,same] <;> grind

theorem machineExact (l : Lang) (e : Expr) (v : V) :
    Path l (.eval e,[]) (.ret v,[]) ↔ v = denote l e := by
  constructor
  · intro h
    have sound {a b : Config} (p : Path l a b) (ok : Valid a) : meaning l b = meaning l a := by
      induction p with
      | refl => rfl
      | more _ ih =>
        have r := preservesMeaning l _ ok
        exact (ih r.1).trans r.2
    exact sound h (by simp [Valid])
  · rintro rfl; exact evaluateTerm ..

end Runtime.Machine
