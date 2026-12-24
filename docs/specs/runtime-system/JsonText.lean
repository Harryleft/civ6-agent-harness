import Lexemes

namespace Runtime.Json
open Runtime.Data Runtime.Ingress

inductive Token where
  | atom (v : Value)
  | left | right | start | stop | colon | comma

def punctuation : Char → Option Token
  | '[' => some .left | ']' => some .right
  | '{' => some .start | '}' => some .stop
  | ':' => some .colon | ',' => some .comma
  | _ => none

def space (c : Char) := c == ' ' || c == '\n' || c == '\t' || c == '\r'
def bare (c : Char) := !space c && (punctuation c).isNone && c != '"'

def literal (limit : Nat) (xs : Chars) : Option Value :=
  match String.ofList xs with
  | "true" => some (.flag true)
  | "false" => some (.flag false)
  | "null" => some .null
  | _ => number limit xs

def next (limit : Nat) (c : Char) (cs : Chars) : Option (List Token × Chars) :=
  if space c then some ([],cs)
  else if c == '"' then
    (quoted (cs.length+1) cs).map fun (s,t) => ([.atom (.text (String.ofList s))],t)
  else match punctuation c with
    | some tok => some ([tok],cs)
    | none => (literal limit (c :: cs.takeWhile bare)).map fun v => ([.atom v],cs.dropWhile bare)

-- No character can be skipped between successive lexical productions.
inductive Segment (limit : Nat) : Chars → List Token → Chars → Prop where
  | ws {c cs} : space c = true → Segment limit (c :: cs) [] cs
  | delim {c cs p} : space c = false → c ≠ '"' → punctuation c = some p →
      Segment limit (c :: cs) [p] cs
  | str {cs s tail} : Spells cs s tail → Segment limit ('"' :: cs) [.atom (.text (String.ofList s))] tail
  | word {c cs v} : bare c = true → literal limit (c :: cs.takeWhile bare) = some v →
      Segment limit (c :: cs) [.atom v] (cs.dropWhile bare)

set_option maxRecDepth 4096 in
theorem pieceShorter (c : Char) (cs : Chars) (x : Char) (tail : Chars)
    (h : piece (c :: cs) = some (x,tail)) : tail.length ≤ cs.length := by
  simp only [piece] at h
  split at h
  · split at h
    · simp only [Bind.bind,Option.bind_eq_some_iff] at h
      obtain ⟨a,_,h⟩ := h
      split at h
      · split at h
        · simp only [Option.bind_eq_some_iff] at h
          obtain ⟨_,_,_,_,eq⟩ := h
          have same := congrArg Prod.snd (Option.some.inj eq)
          dsimp only at same
          rw [← same]; simp only [List.length_cons]; omega
        · contradiction
      · simp only [Option.bind_eq_some_iff] at h
        obtain ⟨_,_,eq⟩ := h
        cases eq; simp only [List.length_cons]; omega
    · obtain ⟨_,_,eq⟩ := Option.map_eq_some_iff.mp h
      cases eq; simp
    · contradiction
  · split at h
    · contradiction
    · cases h; exact Nat.le_refl _

theorem spellingBound {cs s t : Chars} (h : Spells cs s t) :
    s.length + t.length < cs.length := by
  induction h with
  | stop => simp
  | more _ p _ ih =>
    have := pieceShorter _ _ _ _ p
    simp only [List.length_cons]
    omega

theorem nextExact (limit : Nat) (c : Char) (cs tail : Chars) (ts : List Token) :
    next limit c cs = some (ts,tail) ↔ Segment limit (c :: cs) ts tail := by
  constructor
  · unfold next
    split
    · rename_i h; intro eq; cases eq; exact .ws h
    rename_i ns
    split
    · rename_i q; rw [beq_iff_eq] at q; subst c
      intro eq
      obtain ⟨⟨s,t⟩,ok,e⟩ := Option.map_eq_some_iff.mp eq
      cases e
      exact .str ((quoteExact ..).mp ok).1
    rename_i nq
    split
    · rename_i h; intro eq; cases eq; exact .delim (by simpa using ns) (by simpa using nq) h
    · rename_i h; intro eq
      obtain ⟨v,ok,e⟩ := Option.map_eq_some_iff.mp eq
      cases e
      rw [beq_iff_eq] at nq
      exact .word (by simp [bare,ns,nq,h]) ok
  · intro h
    cases h with
    | ws ok => simp [next,ok]
    | delim ns nq ok => simp [next,ns,nq,ok]
    | str ok =>
      have b := spellingBound ok
      simp [next,show space '"' = false from rfl,(quoteExact (cs.length+1) _ _ _).mpr ⟨ok,by omega⟩]
    | word b ok =>
      simp [bare] at b
      simp [next,b,ok]

def scan (limit : Nat) : Nat → Chars → Option (List Token)
  | _, [] => some []
  | 0, _ :: _ => none
  | n+1, c :: cs => do
    let (ts,tail) ← next limit c cs
    return ts ++ (← scan limit n tail)

inductive Tokens (limit : Nat) : Chars → List Token → Prop where
  | done : Tokens limit [] []
  | step {c cs ts tail more} : Segment limit (c :: cs) ts tail → Tokens limit tail more →
      Tokens limit (c :: cs) (ts ++ more)

theorem tokensExact (limit fuel : Nat) (cs : Chars) (ts : List Token) (bound : cs.length ≤ fuel) :
    scan limit fuel cs = some ts ↔ Tokens limit cs ts := by
  induction fuel generalizing cs ts with
  | zero =>
    have : cs = [] := by simpa using bound
    subst cs
    constructor
    · intro h; cases h; exact .done
    · intro h; cases h; rfl
  | succ fuel ih =>
    cases cs with
    | nil =>
      constructor
      · intro h; cases h; exact .done
      · intro h; cases h; rfl
    | cons c cs =>
      have shorter : ∀ {a t}, Segment limit (c :: cs) a t → t.length ≤ fuel := by
        intro a t h
        simp only [List.length_cons] at bound
        cases h with
        | str ok => have := spellingBound ok; omega
        | word => have := (List.dropWhile_sublist (l := cs) bare).length_le; omega
        | _ => omega
      simp only [scan,Bind.bind,Option.bind_eq_some_iff,Prod.exists,Pure.pure,Option.some.injEq,nextExact]
      constructor
      · rintro ⟨a,t,h,b,ok,rfl⟩
        exact .step h ((ih _ _ (shorter h)).mp ok)
      · intro h
        cases h with
        | step p q => exact ⟨_,_,p,_,(ih _ _ (shorter p)).mpr q,rfl⟩

end Runtime.Json
