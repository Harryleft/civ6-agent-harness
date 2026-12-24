-- Generated from gate.py and the tool invocation in server.py.
import Business
import Turn
namespace Runtime.Admission
structure Permissions where
  handoff : Bool
  save : Bool
  replacement : Bool
  popup : Bool
  action : Bool
  congress : Bool
  turn : Bool
  diplomacy : Bool

def flags (n : Nat) : Permissions := ⟨n.testBit 0, n.testBit 1, n.testBit 2, n.testBit 3, n.testBit 4, n.testBit 5, n.testBit 6, n.testBit 7⟩

structure Facts where
  handoff : Bool
  popup : Bool
  replacement : Bool
  save : Bool
  congress : Bool
  congressRefuses : Bool
  diplomacy : Bool
  turn : Bool
  hasEntry : Bool
  sameEntry : Bool
  hasEntity : Bool
  originalOrProduction : Bool
  unitCommand : Bool
  unit : Bool
  exclusive : Bool
  contribution : Bool
  hasUnitId : Bool
  sameSlot : Bool
  pillage : Bool
  city : Bool
  sameCity : Bool
  extension : Bool
  skipUnits : Bool
  stillPending : Bool

def pythonHasPending (pending : List Bool) := pending.any id

def pythonAction (p : Permissions) (s : Facts) : Bool :=
  if (s.hasEntry && (!p.action) && (!s.sameEntry)) then true else
  if (!s.hasEntity) then false else
  if (s.originalOrProduction || (s.unitCommand && s.unit)) then false else
  if (((s.exclusive || s.contribution) && (!p.action)) || (s.unit && s.hasUnitId && (s.sameSlot || (s.pillage || s.contribution))) || (s.city && s.sameCity) || s.extension || (s.unit && s.skipUnits)) then s.stillPending else false

def pythonGate (readOnly io : Bool) (p : Permissions) (s : Facts) : Bool :=
  if (readOnly || (!io)) then false else
  if (s.handoff && (!p.handoff)) then true else
  if (s.popup && (!p.popup)) then true else
  if (s.replacement && (!p.replacement)) then true else
  if (s.save && (!p.save)) then true else
  if (!p.congress && ((s.congress && (!(s.replacement || s.save || s.popup))) && s.congressRefuses)) then true else
  if (!p.diplomacy && s.diplomacy) then true else
  if (!p.turn && s.turn) then true else
  pythonAction p s

end Runtime.Admission
