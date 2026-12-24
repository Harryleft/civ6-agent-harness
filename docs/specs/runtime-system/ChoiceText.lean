import Selections

namespace Runtime.Choices
open Runtime.Government

-- After the Python control-character guard, json.dumps(ensure_ascii=False)
-- only has to escape backslashes and double quotes. Work on Unicode scalars.
def safe (c : Char) : Bool :=
  !(c == '|' || c.toNat < 32 || c.toNat == 133 || c.toNat == 8232 || c.toNat == 8233)

def literalBody : List Char → List Char
  | [] => []
  | c :: cs =>
    if c == '"' || c == '\\' then '\\' :: c :: literalBody cs else c :: literalBody cs

-- Lua short strings, restricted to the escape sequences emitted above.
def parseBody : List Char → Option (List Char × List Char)
  | [] => none
  | '"' :: rest => some ([],rest)
  | '\\' :: c :: rest =>
    if c == '"' || c == '\\' then (parseBody rest).map (fun v => (c :: v.1,v.2)) else none
  | c :: rest => if c == '\\' then none else (parseBody rest).map (fun v => (c :: v.1,v.2))

theorem literalRoundTrip (cs rest : List Char) :
    parseBody (literalBody cs ++ '"' :: rest) = some (cs,rest) := by
  induction cs with
  | nil => rfl
  | cons c cs ih =>
    rw [literalBody]
    by_cases quote : c = '"'
    · subst c
      simp [parseBody,ih]
    by_cases slash : c = '\\'
    · subst c
      simp [parseBody,ih]
    simp [quote,slash,parseBody,ih]

def splitPipe : List Char → List (List Char)
  | [] => [[]]
  | '|' :: tail => [] :: splitPipe tail
  | c :: tail =>
    match splitPipe tail with
    | [] => [[c]]
    | h :: t => (c :: h) :: t

theorem pipeExact (cs tail : List Char) (allowed : cs.all safe) :
    splitPipe (cs ++ '|' :: tail) = cs :: splitPipe tail := by
  induction cs with
  | nil => rfl
  | cons c cs ih =>
    obtain ⟨ok,rest⟩ := Bool.and_eq_true_iff.mp (by simpa only [List.all_cons] using allowed : (safe c && cs.all safe) = true)
    have ne : c ≠ '|' := by intro e; subst c; contradiction
    simp [splitPipe,ih rest]

theorem targetSpelling (s : String) (allowed : s.toList.all safe)
    (code detail : List Char) :
    parseBody (literalBody s.toList ++ '"' :: code) = some (s.toList,code) ∧
    splitPipe (s.toList ++ '|' :: detail) = s.toList :: splitPipe detail :=
  ⟨literalRoundTrip ..,pipeExact _ _ allowed⟩

-- A later engine change is not visible to the completed read. No function
-- on the wire result can separate such histories at client delivery time.
theorem lastReadBoundary (x : Facts) (yes : (readback x).map status = some "confirmed") :
    x.current = x.target ∧
    ¬ ∃ judge : Option String → Bool, ∀ later : Int,
      (judge (readback x) = true ↔ later = x.target) := by
  refine ⟨((confirmedEffective ..).mp yes).2.1,?_⟩
  rintro ⟨judge,all⟩
  have ok := (all x.target).mpr rfl
  have bad := (all (x.target+1)).mp ok
  omega

end Runtime.Choices
