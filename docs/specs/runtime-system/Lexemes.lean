import Bridge

namespace Runtime.Json
open Runtime.Data

abbrev Chars := List Char

def hex (c : Char) : Option Nat :=
  if '0' ≤ c ∧ c ≤ '9' then some (c.toNat - 48)
  else if 'a' ≤ c ∧ c ≤ 'f' then some (c.toNat - 87)
  else if 'A' ≤ c ∧ c ≤ 'F' then some (c.toNat - 55)
  else none

def quad (a b c d : Char) : Option Nat := do
  return (← hex a) * 4096 + (← hex b) * 256 + (← hex c) * 16 + (← hex d)

def high (x : Nat) := decide (0xd800 ≤ x ∧ x < 0xdc00)
def low (x : Nat) := decide (0xdc00 ≤ x ∧ x < 0xe000)
def scalar (x y : Nat) := 65536 + (x - 0xd800) * 1024 + (y - 0xdc00)

theorem pairExact (x y : Nat) (h : high x = true) (l : low y = true) :
    65536 ≤ scalar x y ∧ scalar x y ≤ 1114111 ∧
    (scalar x y - 65536) / 1024 + 0xd800 = x ∧
    (scalar x y - 65536) % 1024 + 0xdc00 = y := by
  simp [high,low] at h l
  unfold scalar
  omega

def escape : Char → Option Char
  | '"' => some '"' | '\\' => some '\\' | '/' => some '/'
  | 'b' => some (Char.ofNat 8) | 'f' => some (Char.ofNat 12)
  | 'n' => some '\n' | 'r' => some '\r' | 't' => some '\t'
  | _ => none

def piece : Chars → Option (Char × Chars)
  | [] => none
  | c :: cs =>
    if c == '\\' then
      match cs with
      | 'u' :: a :: b :: d :: e :: tail => do
        let x ← quad a b d e
        if high x then
          let '\\' :: 'u' :: f :: g :: i :: j :: rest := tail | none
          let y ← quad f g i j
          guard (low y)
          return (Char.ofNat (scalar x y),rest)
        else
          guard (!low x)
          return (Char.ofNat x,tail)
      | k :: tail => (escape k).map (·,tail)
      | [] => none
    else if c == '"' || c.toNat < 32 then none else some (c,cs)

-- The cap is a structural recursion bound, not a message size limit.
def quoted : Nat → Chars → Option (Chars × Chars)
  | 0, _ => none
  | _+1, [] => none
  | n+1, c :: cs =>
    if c == '"' then some ([],cs) else do
      let (x,tail) ← piece (c :: cs)
      let (xs,rest) ← quoted n tail
      return (x :: xs,rest)

inductive Spells : Chars → Chars → Chars → Prop where
  | stop (rest) : Spells ('"' :: rest) [] rest
  | more {c cs x tail xs rest} : c ≠ '"' → piece (c :: cs) = some (x,tail) →
      Spells tail xs rest → Spells (c :: cs) (x :: xs) rest

theorem quoteExact (n : Nat) (input out rest : Chars) :
    quoted n input = some (out,rest) ↔ Spells input out rest ∧ out.length < n := by
  induction n generalizing input out rest with
  | zero => simp [quoted]
  | succ n ih =>
    cases input with
    | nil =>
      simp only [quoted,reduceCtorEq,false_iff]
      rintro ⟨h,_⟩; cases h
    | cons c cs =>
      rw [quoted]
      split
      · rename_i eq
        rw [beq_iff_eq] at eq
        subst c
        constructor
        · intro h; cases h; exact ⟨.stop _, Nat.succ_pos _⟩
        · rintro ⟨h,_⟩; cases h <;> first | rfl | contradiction
      · rename_i ne
        rw [beq_iff_eq] at ne
        simp only [Bind.bind,Option.bind_eq_some_iff,Prod.exists,Pure.pure,Option.some.injEq]
        constructor
        · rintro ⟨x,t,h,xs,r,h',eq⟩
          cases eq
          obtain ⟨p,b⟩ := (ih ..).mp h'
          exact ⟨.more ne h p,Nat.succ_lt_succ b⟩
        · rintro ⟨h,b⟩
          cases h with
          | stop => contradiction
          | more _ h p => exact ⟨_,_,h,_,_,(ih ..).mpr ⟨p,Nat.lt_of_succ_lt_succ b⟩,rfl⟩

-- Exact integer arithmetic for normal/subnormal binary64 and ties to even.
def nearest (a b : Nat) :=
  let q := a / b
  let twice := 2 * (a % b)
  if twice > b || (twice == b && q % 2 == 1) then q + 1 else q

theorem halfEven (a b : Nat) (tie : 2 * (a % b) = b) :
    nearest a b % 2 = 0 ∧ (nearest a b = a / b ∨ nearest a b = a / b + 1) := by
  simp only [nearest,tie]
  split <;> simp_all <;> omega

def magnitude (m : Nat) (power : Int) (digits : Nat) : Nat :=
  if m == 0 || power < -(digits : Int) - 324 then 0 else
  if power > 308 then 2047 * 2^52 else
  let a := m * 10^power.toNat
  let b := 10^(-power).toNat
  let trial := (a.log2 : Int) - b.log2
  let exponent := if a * 2^(-trial).toNat < b * 2^trial.toNat then trial - 1 else trial
  let shift := 52 - max (-1022) exponent
  let significand := nearest (a * 2^shift.toNat) (b * 2^(-shift).toNat)
  min (2047 * 2^52) ((exponent + 1022).toNat * 2^52 + significand)

def sign : Chars → Bool × Chars
  | '-' :: xs => (true,xs)
  | xs => (false,xs)

def decimal (cs : Chars) := cs.foldl (fun n c => n * 10 + (c.toNat - 48)) 0

def exponentPart : Chars → Option Int
  | [] => some 0
  | c :: cs => do
    guard (c == 'e' || c == 'E')
    let (neg,ds) := if cs.head? == some '+' then (false,cs.tail) else sign cs
    guard (!ds.isEmpty && ds.all Char.isDigit)
    let n := decimal ds
    return if neg then -(n : Int) else n

def number (limit : Nat) (raw : Chars) : Option Value := do
  let (neg,unsigned) := sign raw
  let whole := unsigned.takeWhile Char.isDigit
  let tail := unsigned.dropWhile Char.isDigit
  guard (!whole.isEmpty && (whole.head? != some '0' || whole.length == 1))
  if tail.isEmpty then
    guard (limit == 0 || whole.length ≤ limit)
    let n := decimal whole
    return .integer (if neg then -(n : Int) else n)
  let dot := tail.head? == some '.'
  let frac := if dot then tail.tail.takeWhile Char.isDigit else []
  guard (!dot || !frac.isEmpty)
  let e ← exponentPart (if dot then tail.tail.dropWhile Char.isDigit else tail)
  let m := decimal (whole ++ frac)
  let mag := magnitude m (e - frac.length) (whole.length + frac.length)
  return .floating (UInt64.ofNat ((if neg then 2^63 else 0) + mag))

-- In particular an exponent or a fractional part can never produce an
-- integer receipt_id, even if rounding yields an integral value.
theorem digitsOnly (cs : Chars) :
    cs.dropWhile Char.isDigit = [] ↔ ∀ c ∈ cs, c.isDigit = true := by
  induction cs with
  | nil => simp
  | cons c cs ih =>
    cases h : c.isDigit <;> simp [List.dropWhile,h,ih]

theorem integerToken (limit : Nat) (cs : Chars) (i : Int) :
    number limit cs = some (.integer i) ↔
    let (negative,ds) := sign cs
    ds ≠ [] ∧ (∀ c ∈ ds, c.isDigit = true) ∧
    (ds.head? = some '0' → ds.length = 1) ∧
    (limit = 0 ∨ ds.length ≤ limit) ∧
    i = (if negative then -(decimal ds : Int) else decimal ds) := by
  unfold number
  cases h : sign cs with
  | mk neg ds =>
    by_cases stop : ds.dropWhile Char.isDigit = []
    · have whole : ds.takeWhile Char.isDigit = ds := by
        simpa [stop] using (List.takeWhile_append_dropWhile (l := ds) (p := Char.isDigit))
      simp [whole,stop,← digitsOnly,guard,Alternative.failure,Option.bind_eq_some_iff]
      split <;> simp_all <;> grind
    · simp [← digitsOnly,stop,Option.bind_eq_some_iff]

theorem placeValue (cs : Chars) (d : Char) :
    decimal (cs ++ [d]) = 10 * decimal cs + (d.toNat - 48) := by
  simp [decimal,Nat.mul_comm]

def exponentDigits (cs : Chars) :=
  match cs with
  | '+' :: xs | '-' :: xs => xs
  | _ => cs

def Exponent : Chars → Prop
  | [] => True
  | e :: cs => (e = 'e' ∨ e = 'E') ∧ exponentDigits cs ≠ [] ∧
      ∀ c ∈ exponentDigits cs, c.isDigit = true

theorem exponentExact (cs : Chars) :
    (exponentPart cs).isSome = true ↔ Exponent cs := by
  cases cs with
  | nil => simp [exponentPart,Exponent]
  | cons e cs =>
    have h : (if cs.head? == some '+' then (false,cs.tail) else sign cs).2 = exponentDigits cs := by
      cases cs with
      | nil => rfl
      | cons a as =>
        by_cases plus : a = '+'
        · subst a; rfl
        by_cases minus : a = '-'
        · subst a; rfl
        simp [exponentDigits,sign,plus,minus]
    simp [exponentPart,Exponent,guard,Alternative.failure,List.all_eq_true]
    split <;> simp_all <;> grind

def DecimalTail : Chars → Prop
  | [] => False
  | '.' :: cs => cs.takeWhile Char.isDigit ≠ [] ∧ Exponent (cs.dropWhile Char.isDigit)
  | c :: cs => Exponent (c :: cs)

theorem floatToken (limit : Nat) (cs : Chars) :
    (∃ b, number limit cs = some (.floating b)) ↔
    let ds := (sign cs).2
    let whole := ds.takeWhile Char.isDigit
    whole ≠ [] ∧ (whole.head? = some '0' → whole.length = 1) ∧
      DecimalTail (ds.dropWhile Char.isDigit) := by
  unfold number
  cases h : sign cs with
  | mk neg ds =>
    cases tail : ds.dropWhile Char.isDigit with
    | nil =>
      simp [tail,DecimalTail,Option.bind_eq_some_iff]
    | cons c rest =>
      by_cases dot : c = '.'
      · subst c
        simp [tail,DecimalTail,Option.bind_eq_some_iff,guard,Alternative.failure,← exponentExact,
          Option.isSome_iff_exists]
        split <;> simp_all <;> grind
      · simp [tail,DecimalTail,dot,Option.bind_eq_some_iff,guard,Alternative.failure,← exponentExact,
          Option.isSome_iff_exists]
        split <;> simp_all <;> grind

end Runtime.Json
