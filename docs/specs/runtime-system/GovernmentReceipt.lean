import GovernmentRun
import Entry

namespace Runtime.GovernmentReceipt
open Runtime.Choices Runtime.Government Runtime.Observation Runtime.GovernmentRun
open Runtime.ChoiceOutput Runtime.Delivery Runtime.Data

def contract : Project.Contract := ⟨"change_government", .write, false, true, 0, 0⟩

theorem governmentMember : contract ∈ Project.entries := by
  unfold contract Project.entries
  -- The catalog can gain entries before change_government. Match the
  -- entire contract, independently of its position in the list.
  repeat (first | exact List.Mem.head _ | apply List.Mem.tail)

structure Invocation where
  input : Choices.Input
  gate : Admission.AtBoundary
  intent : Intent
  scope : ChoiceScope.World
  first : Option ChoiceScope.World
  last : Option ChoiceScope.World
  finished : Option Bool
  native : Native
  reads : List GovernmentRun.Attempt
  rid : String

-- The first world guard precedes the terminal-state test, the second
-- follows preparation and precedes mutation. A continuation refers to
-- these original observations. It never enters the native send a second time.
def permitted (v : Invocation) :=
  parseGovernment v.input == some v.intent.target &&
  Admission.observed contract v.gate == .blocked false &&
  v.intent.operation == "change_government" && v.intent.owner == (v.scope.owner : Int) &&
  v.intent.target.toList.all safe && v.first == some v.scope &&
  v.finished == some false && v.last == some v.scope

def Admitted (v : Invocation) :=
  Requested v.input v.intent.target ∧ Admission.expected contract v.gate = .blocked false ∧
  v.intent.operation = "change_government" ∧ v.intent.owner = (v.scope.owner : Int) ∧
  Allowed v.intent.target ∧ v.first = some v.scope ∧ v.finished = some false ∧ v.last = some v.scope

theorem governmentAdmission (v : Invocation) : permitted v ↔ Admitted v := by
  simp only [permitted,Admitted,Allowed,Bool.and_eq_true,beq_iff_eq,
    Admission.decisionExact _ governmentMember,governmentInput,and_assoc]

def source (v : Invocation) :=
  ∀ idx hash noop, preflight v.native.prepare v.intent.target = some (idx,hash,noop) →
    ∀ p ∈ v.reads, E1 v.input v.intent p (link v.native idx hash noop p.reading)

def run (v : Invocation) : Option (String × Bool) := do
  guard (permitted v)
  let (_,_,noop) ← preflight v.native.prepare v.intent.target
  let phase ← GovernmentRun.execute v.intent v.scope v.reads
  return (phase,noop)

def Confirmed (v : Invocation) (noop : Bool) :=
  Admitted v ∧ ∃ idx hash, Eligible v.native.prepare v.intent.target idx hash noop ∧
    ∃ prior r rest, v.reads.map (classifyRead v.scope) = prior ++ .sample r :: rest ∧
      (∀ u ∈ prior, Retry (fun p => check v.input v.intent (link v.native idx hash noop p)) u) ∧
      EffectiveAt v.input v.intent (link v.native idx hash noop r)

theorem governmentResult (v : Invocation) (key : Allowed v.intent.token) (wire : source v)
    (noop : Bool) :
    run v = some ("confirmed",noop) ↔ Confirmed v noop := by
  unfold run Confirmed
  have admission := governmentAdmission v
  by_cases pass : permitted v = true
  · have target := ((admission.mp pass).2.2.2.2.1)
    simp only [pass,guard,↓reduceIte,Bind.bind,← governmentPreflight,
      admission.mp pass,true_and]
    cases eq : preflight v.native.prepare v.intent.target with
    | none => simp
    | some shape =>
      obtain ⟨idx,hash,same⟩ := shape
      rw [nativePolling _ _ _ _ (link v.native idx hash same) key target (wire _ _ _ eq)]
      simp only [Option.bind_some,Option.bind_eq_some_iff,pure,Option.some.injEq,Prod.mk.injEq,
        firstEvidence]
      cases same <;> cases noop <;>
        simp [check,EffectiveAt,requestedGovernmentEffective,and_assoc]
  · have denied : ¬Admitted v := mt admission.mpr pass
    simp [pass,guard,denied,failure]

-- All fields originating at ActionLifecycle._confirm are set here.
def label (noop : Bool) := if noop then "GOVERNMENT_UNCHANGED" else "GOVERNMENT_CHANGED"

def outcome (v : Invocation) : Value :=
  .object [("version",.integer 1),("kind",.text "action"),("status",.text "confirmed"),("code",.null),
    ("data",.object [("action",.text "change_government"),
    ("entity",.array [.text "player",.integer v.intent.owner]),("request_id",.text v.rid),
    ("submitted",.flag true),("target",.text v.intent.target)])]

def message (v : Invocation) (noop : Bool) := label noop ++ "|" ++ v.intent.target

-- The original request can be the current request, or a submitted row
-- from an earlier call. Only a client-tagged repeat gets paired into the
-- same receipt. An untagged repeat was discarded by _finish_request.
inductive Path where
  | initial
  | repeatWithoutClient
  | repeatWithClient (confirmation : Nat)

structure JournalInput where
  original : Nat
  epoch : Nat
  path : Path
  committed : Bool

def newest (j : JournalInput) :=
  match j.path with
  | .repeatWithClient k => k
  | _ => j.original

def command (v : Invocation) (j : JournalInput) (db : Delivery.DB) (noop : Bool) : Delivery.Call :=
  let discard := match j.path with | .repeatWithClient k => some k | _ => none
  let take := fun k => k == j.original || discard == some k
  let noSkips := db.rows.all (fun r => !r.batch.isNone || !take r.id || r.roster.isNone)
  ⟨⟨newest j,j.epoch,false,discard,none⟩,take,if discard.isSome then 2 else 1,
    "change_government",message v noop,some (outcome v),false,noSkips,j.committed⟩

def envelope (v : Invocation) (j : JournalInput) (noop : Bool) : Value :=
  .object [("result",.text (message v noop)), ("outcome",outcome v), ("runtime_receipt",.integer (newest j))]

def published (v : Invocation) (j : JournalInput) (db : Delivery.DB) :
    Option (Delivery.DB × Value) := do
  let (phase,noop) ← run v
  guard (phase == "confirmed")
  let (new,committed) := transaction (command v j db noop) db
  guard committed
  return (new,envelope v j noop)

theorem governmentPublished (v : Invocation) (j : JournalInput) (db out : Delivery.DB) (reply : Value)
    (key : Allowed v.intent.token) (wire : source v) :
    published v j db = some (out,reply) ↔
      ∃ noop, Confirmed v noop ∧ reply = envelope v j noop ∧
        ∃ rows, Authorized (command v j db noop) db rows ∧
          out = store db rows (receipt (command v j db noop) db) := by
  simp only [← governmentResult v key wire,← (deliveryAtomic ..).1]
  cases eq : run v with
  | none => simp [published,eq]
  | some pair =>
    obtain ⟨phase,noop⟩ := pair
    by_cases yes : phase = "confirmed"
    · subst phase
      cases h : transaction (command v j db noop) db with
      | mk new ok =>
        cases ok <;> simp [published,eq,guard,h,failure] <;> grind
    · simp [published,eq,guard,yes,failure]

end Runtime.GovernmentReceipt
