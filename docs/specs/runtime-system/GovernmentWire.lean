import Observation
import ChoiceText
import Business

namespace Runtime.GovernmentWire
open Runtime.Choices Runtime.Business

def classify (confirm : Bool) (line : String) : Line :=
  ⟨line.startsWith "ERR:" || line.startsWith "MAYBE:" || line.startsWith "Error:" ||
      (confirm && line.startsWith "CHOICE_OBSERVED|"),
   line.startsWith (if confirm then "CHOICE_CONFIRMED|" else "CHOICE_REQUEST|"),
   (splitPipe line.toList).map String.ofList⟩

def uniqueRow (lines : List String) (confirm : Bool) (width : Nat) :=
  readOne (lines.map (classify confirm)) (· == width)

def Row (lines : List String) (confirm : Bool) (fields : List String) :=
  (∀ s ∈ lines, ¬ s.startsWith "ERR:" ∧ ¬ s.startsWith "MAYBE:" ∧ ¬ s.startsWith "Error:" ∧
    (confirm → ¬ s.startsWith "CHOICE_OBSERVED|")) ∧
  (lines.filter (fun s => s.startsWith (if confirm then "CHOICE_CONFIRMED|" else "CHOICE_REQUEST|"))).map
    (fun s => (splitPipe s.toList).map String.ofList) = [fields]

theorem playerChoiceRow (lines : List String) (confirm : Bool) (width : Nat) (fields : List String) :
    uniqueRow lines confirm width = some fields ↔ Row lines confirm fields ∧ fields.length = width := by
  rw [uniqueRow, oneExact]
  simp [Row,List.filter_map,Function.comp_def,classify, and_assoc]

-- The literal target in re.escape is consumed before either decimal,
-- even for identifiers containing commas and regex metacharacters.
def positive (xs : List Char) :=
  match xs with
  | [] => false
  | h :: t => h != '0' && h.isDigit && t.all Char.isDigit

def interval (target detail : String) :=
  let heading := ("target:" ++ target ++ ",anarchy_until:").toList
  let sep := ",remaining:".toList
  let tail := detail.toList.drop heading.length
  let after := tail.dropWhile Char.isDigit
  heading.isPrefixOf detail.toList && positive (tail.takeWhile Char.isDigit) &&
    sep.isPrefixOf after && positive (after.drop sep.length)

inductive Phase where | confirmed | started deriving DecidableEq

def parseFields (ticket target : String) (row req : List String) : Option Phase := do
  let [_, t, op, id, label, detail] := row | none
  let [_, u, flag, name] := req | none
  if !(t == ticket && op == "change_government" && id == target && u == ticket) then none
  else if !(flag == "true" || flag == "false") then none
  else if name != target then none
  else if label == "GOVERNMENT_CHANGE_STARTED" && flag != "true" then
    if interval target detail then some .started else none
  else if detail == target && label == (if flag == "true" then "GOVERNMENT_UNCHANGED" else "GOVERNMENT_CHANGED")
    then some .confirmed else none

def ValidPair (ticket target : String) (phase : Phase) (row req : List String) :=
  ∃ tag head flag label detail,
    row = [tag,ticket,"change_government",target,label,detail] ∧ req = [head,ticket,flag,target] ∧
    match phase with
    | .confirmed => detail = target ∧ ((flag = "true" ∧ label = "GOVERNMENT_UNCHANGED") ∨
      (flag = "false" ∧ label = "GOVERNMENT_CHANGED"))
    | .started => flag = "false" ∧ label = "GOVERNMENT_CHANGE_STARTED" ∧ interval target detail

theorem governmentPair (ticket target : String) (phase : Phase) (row req : List String)
    (width : row.length = 6) (small : req.length = 4) :
    parseFields ticket target row req = some phase ↔ ValidPair ticket target phase row req := by
  iterate 6
    rcases row with _ | ⟨_, row⟩
    · simp at width
  iterate 4
    rcases req with _ | ⟨_, req⟩
    · simp at small
  simp at width small
  subst row req
  cases phase <;> simp [parseFields,ValidPair,and_assoc,exists_and_left,exists_and_right] <;> grind

def readPhase (ticket target : String) (lines : List String) : Option Phase := do
  let row ← uniqueRow lines true 6
  let req ← uniqueRow lines false 4
  parseFields ticket target row req

theorem governmentLines (ticket target : String) (phase : Phase) (lines : List String) :
    readPhase ticket target lines = some phase ↔
      ∃ row req, Row lines true row ∧ Row lines false req ∧ ValidPair ticket target phase row req := by
  simp only [readPhase,Bind.bind,Option.bind_eq_some_iff,playerChoiceRow]
  constructor
  · rintro ⟨row,⟨a,w⟩,req,⟨b,s⟩,ok⟩
    exact ⟨row,req,a,b,(governmentPair _ _ _ _ _ w s).mp ok⟩
  · rintro ⟨row,req,a,b,ok⟩
    have sizes : row.length = 6 ∧ req.length = 4 := by
      obtain ⟨_,_,_,_,_,r,q,_⟩ := ok
      simp [r,q]
    exact ⟨row,⟨a,sizes.1⟩,req,⟨b,sizes.2⟩,(governmentPair _ _ _ _ _ sizes.1 sizes.2).mpr ok⟩

open Runtime.Government

def emitted (x : Facts) (ticket label detail : String) :=
  (["CHOICE_CONFIRMED",ticket,"change_government",x.request,label,detail],
   ["CHOICE_REQUEST",ticket,if x.noop then "true" else "false",x.request])

theorem governmentWireEffect (x : Facts) (ticket label detail : String) (lines : List String)
    (native : readback x = some label)
    (value : label ≠ "GOVERNMENT_CHANGE_STARTED" → detail = x.request)
    (resultRow : Row lines true (emitted x ticket label detail).1)
    (requestRow : Row lines false (emitted x ticket label detail).2) :
    (readPhase ticket x.request lines = some .confirmed ↔
      BoundTarget x ∧ x.current = x.target ∧ x.first = some false ∧ Considered x) ∧
    (readPhase ticket x.request lines = some .started ↔
      label = "GOVERNMENT_CHANGE_STARTED" ∧ interval x.request detail) := by
  have result := (playerChoiceRow lines true 6 _).mpr ⟨resultRow,rfl⟩
  have request := (playerChoiceRow lines false 4 _).mpr ⟨requestRow,rfl⟩
  rw [← confirmedEffective,native]
  unfold readPhase
  rw [result,request]
  unfold readback at native
  split at native
  · contradiction
  split at native
  · split at native
    · cases same : x.noop <;> simp [same] at native <;> subst label <;>
        simp [emitted,parseFields,same,status,value]
    · contradiction
  · split at native
    · rename_i accepted
      have changed : x.noop = false := by simp at accepted; grind
      simp at native
      subst label
      cases h : interval x.request detail <;> simp [emitted,parseFields,status,changed,h]
    · contradiction

open Runtime.Observation Runtime.Delivery

-- Each sample contains the native observation and the complete received
-- lines for that poll. A lost poll and a scope conflict use Read's other
-- constructors. Keep transport fidelity separate from parser correctness.
structure Sample where
  observed : Reading
  lines : List String

def Bound (a : Choices.Input) (i : Intent) (r : Reading) :=
  parseGovernment a == some i.target && i.operation == "change_government" &&
    authentic i r.ticket r.busy && r.facts.request == r.ticket.target &&
    r.facts.noop == r.ticket.noop

def Delivered (i : Intent) (s : Sample) : Prop :=
  let x := s.observed.facts
  match readback x with
  | none => ∃ line ∈ s.lines, line.startsWith "CHOICE_OBSERVED|"
  | some label => ∃ detail,
    (label ≠ "GOVERNMENT_CHANGE_STARTED" → detail = x.request) ∧
    (label = "GOVERNMENT_CHANGE_STARTED" → interval x.request detail) ∧
    Row s.lines true (emitted x i.token label detail).1 ∧
    Row s.lines false (emitted x i.token label detail).2

def phaseText : Phase → String
  | .started => "started"
  | .confirmed => "confirmed"

def received (a : Choices.Input) (i : Intent) (s : Sample) : Option String :=
  if Bound a i s.observed then (readPhase i.token i.target s.lines).map phaseText else none

theorem receivedSample (a : Choices.Input) (i : Intent) (s : Sample) (ok : Delivered i s) :
    received a i s = check a i s.observed := by
  unfold received check governmentOutcome
  split
  · rename_i eligible
    unfold Bound at eligible
    rw [ite_eq_left eligible]
    have target : i.target = s.observed.facts.request := by
      simp [authentic] at eligible
      grind
    rw [target]
    unfold Delivered at ok
    dsimp only at ok
    cases h : readback s.observed.facts with
    | none =>
      rw [h] at ok
      obtain ⟨line,member,bad⟩ := ok
      cases eq : readPhase i.token s.observed.facts.request s.lines with
      | none => rfl
      | some phase =>
        obtain ⟨_,_,row,_⟩ := (governmentLines ..).mp eq
        exact False.elim ((row.1 line member).2.2.2 rfl bad)
    | some label =>
      rw [h] at ok
      obtain ⟨detail,effective,started,result,request⟩ := ok
      obtain ⟨confirmed,began⟩ := governmentWireEffect _ _ _ _ _ h effective result request
      by_cases transition : label = "GOVERNMENT_CHANGE_STARTED"
      · rw [began.mpr ⟨transition,started transition⟩,transition]
        rfl
      · have yes : (readback s.observed.facts).map status = some "confirmed" := by
          simp [h,status,transition]
        rw [confirmed.mpr ((confirmedEffective ..).mp yes)]
        simp [phaseText,status,transition]
  · rename_i bad
    unfold Bound at bad
    rw [ite_eq_right bad]

def forget : Read Sample → Read Reading
  | .sample s => .sample s.observed
  | .missing => .missing
  | .conflict => .conflict

theorem receivedPoll (a : Choices.Input) (i : Intent) (rs : List (Read Sample))
    (ok : ∀ s, .sample s ∈ rs → Delivered i s) :
    poll (received a i) rs = poll (check a i) (rs.map forget) := by
  induction rs with
  | nil => rfl
  | cons r rs ih =>
    have tail := ih (fun s h => ok s (by simp [h]))
    cases r with
    | conflict => rfl
    | missing => exact tail
    | sample s => simp [poll,forget,receivedSample a i s (ok s (by simp)),tail]

theorem receivedCommit (a : Choices.Input) (i : Intent) (rs : List (Read Sample))
    (ok : ∀ s, .sample s ∈ rs → Delivered i s)
    (call : Delivery.Call) (fields : List (String × Runtime.Data.Value)) (d out : DB) :
    let f := finalize call "confirmed" fields
    (poll (received a i) rs = some "confirmed" ∧ transaction f d = (out,true)) ↔
      (∃ before r later, rs.map forget = before ++ .sample r :: later ∧
        (∀ u ∈ before, Retry (check a i) u) ∧ EffectiveAt a i r) ∧
      ∃ after, Authorized f d after ∧ out = store d after (receipt f d) := by
  dsimp only
  rw [receivedPoll a i rs ok,observedGovernment,(deliveryAtomic ..).1]

end Runtime.GovernmentWire
