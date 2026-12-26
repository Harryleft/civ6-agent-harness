import Bound
namespace Runtime.Business

-- The input lexer supplies a tag classification and the split fields.
structure Line where
  forbidden : Bool
  selected : Bool
  fields : List String

def readOne (lines : List Line) (lengthOK : Nat → Bool) : Option (List String) :=
  if lines.any Line.forbidden then none else
  let rows := (lines.filter Line.selected).map Line.fields
  if rows.length != 1 then none else
  rows.head?.bind fun row => if lengthOK row.length then some row else none

inductive Decision where | keep | raze | reject | libFounder | libPrevious deriving DecidableEq
def directive : Decision → String
  | .keep => "KEEP"
  | .raze => "RAZE"
  | .reject => "REJECT"
  | .libFounder => "LIBERATE_FOUNDER"
  | .libPrevious => "LIBERATE_PREVIOUS_OWNER"

structure CityView where
  record : Bool
  token : Bool
  identifier : Bool
  action : Bool
  scope : Bool
  entered : Bool
  returned : Bool
  started : Bool
  idle : Bool
  resolved : Bool
  plotExists : Bool
  samePlot : Bool
  cityExists : Bool
  sameCity : Bool
  ours : Bool
  sameX : Bool
  sameY : Bool
  removed : Bool
  emptyPlot : Bool
  gone : Bool
  transferEvent : Bool
  recipient : Bool
  founder : Bool

def luaCity (a : Decision) (v : CityView) : Bool :=
  (v.record && v.token && v.identifier && v.action && v.scope && v.entered && v.returned && v.started && v.idle && v.resolved && v.plotExists && v.samePlot) &&
    match a with
    | .keep => v.cityExists && v.sameCity && v.ours && v.sameX && v.sameY
    | .raze => v.removed && v.emptyPlot && v.gone
    | _ => v.cityExists && v.transferEvent && v.recipient && v.sameX && v.sameY && v.founder && v.gone

def pythonCity (a : Decision) (uniqueFive matchHeader captured rebelled : Bool) : Bool :=
  uniqueFive && matchHeader && ((captured && (a != .reject)) || (rebelled && (a == .keep || a == .reject)))

def pythonUnit (canonical : Bool) (actual requested : Nat) : Bool :=
  canonical && decide (actual ≤ 4294967295) &&
    (if requested ≥ 65536 then (actual == requested) else (actual % 65536 == requested))

inductive Mode where | spread | condemn | inquisition | prophet | greatPerson | greatWork deriving DecidableEq
inductive Action where | spread | activate | launch | condemn deriving DecidableEq
def pythonEffect : Mode → Action
  | .inquisition => .launch
  | .condemn => .condemn
  | .spread => .spread
  | .prophet => .activate
  | .greatPerson => .activate
  | .greatWork => .activate
def pythonDebit (exact free decreased : Bool) := (exact && (free || decreased))
def luaItemDebit (exact free decreased : Bool) := (exact && (free || decreased))
def luaItemPermit (free decreased : Bool) := (free || decreased)
def luaTileDebit (exact free decreased : Bool) := (exact && (free || decreased))
def luaTilePermit (free decreased : Bool) := (free || decreased)

def pythonContinue (structured receipt failed valid coded good readOnly action confirmed flagged : Bool) : Bool :=
  (if structured then !receipt && !(failed || (!valid) || coded || (!good) || ((!readOnly) && ((!action) || (!confirmed)))) else readOnly) && !flagged

def pythonReligion (requested reported : List String)
    (uniqueRow sameHeader validStatus pantheon : Bool) : Bool :=
  if (true && ((!uniqueRow) || (reported != requested))) then false else
  if ((!uniqueRow) || (!sameHeader) || (!validStatus)) then false else
  reported.length == (if pantheon then 1 else if requested.length = 4 then 4 else 3)

end Runtime.Business
