import ScopeTrace
import Decimal

namespace Runtime.ChoiceScope
open Runtime.ChoiceOutput Runtime.Choices Runtime.Json

-- The four strings are primitive Lua read results after %.0f formatting.
-- Empty strings are failures. No caller supplies a parsed identity.
structure RawProbe where
  civ : String
  seed : String
  turn : String
  owner : String
  printable : Allowed civ ∧ Allowed seed ∧ Allowed turn ∧ Allowed owner

def payload (p : RawProbe) :=
  joinField p.civ (joinField p.seed (joinField p.turn p.owner))

def unsigned (eval : Chars → Nat) (cs : Chars) : Option Int :=
  if !cs.isEmpty && cs.all Char.isDigit then some (eval cs) else none

def signed (eval : Chars → Nat) : Chars → Option Int
  | '-' :: cs => (unsigned eval cs).map Neg.neg
  | cs => unsigned eval cs

def bounded (n : Option Int) (ceiling : Option Nat) : Option Nat := do
  let x ← n
  guard (0 ≤ x && ceiling.all (x.toNat ≤ ·))
  return x.toNat

def civName (s : String) : Option String :=
  let head := "CIVILIZATION_"
  let tail := s.toList.drop head.toList.length
  if s.startsWith head && !tail.isEmpty &&
      tail.all (fun c => c.isUpper || c.isDigit || c == '_')
  then some (String.ofList tail).toLower else none

def decode (eval : Chars → Nat) (c s t o : String) : Probe :=
  ⟨civName c, signed eval s.toList, bounded (signed eval t.toList) none,
    bounded (signed eval o.toList) (some 63)⟩

def RawProbe.value (p : RawProbe) := decode baseTen p.civ p.seed p.turn p.owner

def identityRow (s : String) : Option Probe :=
  match fields s with
  | [_,c,seed,t,o] => some (decode decimal c seed t o)
  | _ => none

def readRows (tag : String) (lines : List String) :=
  (lines.filter (·.startsWith tag)).map identityRow

def windowAt (w : World) (lines : List String) :=
  bracket w (readRows "ACTION_IDENTITY|" lines) (readRows "CHOICE_IDENTITY|" lines) false

theorem probeDecoded (p : RawProbe) (tag : String) (ok : Allowed tag) :
    identityRow (joinField tag (payload p)) = some p.value := by
  obtain ⟨c,s,t,o⟩ := p.printable
  unfold identityRow payload
  rw [nextField _ _ ok,nextField _ _ c,nextField _ _ s,nextField _ _ t,endField _ o,
      show decimal = baseTen from funext decimalExact]
  rfl

set_option maxHeartbeats 1500000 in
theorem printedScope (w : World) (lo hi : RawProbe) (ticket : String) (x : Government.Facts)
    (finish duration : DecimalPrint) (reason : String) :
    windowAt w ((nativePrint (payload lo) (payload hi) ticket x finish duration reason).filter
      (· != "---END---")) = bracket w [some lo.value] [some hi.value] false := by
  have first := probeDecoded lo "ACTION_IDENTITY" (by decide)
  have last := probeDecoded hi "CHOICE_IDENTITY" (by decide)
  have clean (a : String) (lines : List String) (diff : "---END---".startsWith a = false) :
      readRows a (lines.filter (· != "---END---")) = readRows a lines := by
    induction lines with
    | nil => rfl
    | cons s ss ih =>
      by_cases eq : s = "---END---"
      · subst s
        simp [readRows,diff] at ih ⊢
        exact ih
      · simp [readRows,eq] at ih ⊢
        cases head : s.startsWith a <;> simp [head,ih]
  unfold windowAt
  rw [clean _ _ (by decide),clean "CHOICE_IDENTITY|" _ (by decide)]
  unfold nativePrint
  split <;>
    simp only [readRows,before,after,ChoiceOutput.request,reply,List.filter_cons,startsJoined] <;>
    simp [List.isPrefixOf_cons_cons,first,last]

end Runtime.ChoiceScope
