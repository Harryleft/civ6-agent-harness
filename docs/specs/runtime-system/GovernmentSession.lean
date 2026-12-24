import GovernmentDispatch

namespace Runtime.GovernmentReceipt
open Runtime.Choices Runtime.ChoiceScope Runtime.Data Runtime.Delivery Runtime.Transport

-- At _valid_call the SDK must agree on the exact _meta value; otherwise
-- the frame never reaches _client_request_id.
def clientTag : Value → Option String
  | .text s => if hex32 s then some s else none
  | _ => none

def clientOf (a : Choices.Input) : Option String := do
  let v ← Bridge.dispatch (Json.codec a.limit a.sdk) a.raw
  clientTag (Bridge.token v)

theorem frameClient (a : Choices.Input) (name : String) (good : Requested a name) :
    ∃ text v projected, text.toUTF8 = a.raw ∧ Json.Document a.limit text v ∧
      (v.field "params").field "arguments" = .object [("government_type",.text name)] ∧
      a.sdk text = some projected ∧ projected.token = Bridge.token v ∧
      clientOf a = clientTag projected.token := by
  obtain ⟨text,v,lf,utf,data,clean,envelope,view,_,args⟩ := good
  have same := (Json.textToTool a.limit a.sdk a.raw v).mpr ⟨text,lf,utf,data,clean,envelope,view⟩
  refine ⟨text,v,Bridge.original v,utf,data,args,view,rfl,?_⟩
  unfold clientOf
  rw [same]
  rfl

theorem hexTokenAllowed (ticket : String) (h : hex32 ticket) : ChoiceOutput.Allowed ticket := by
  have ok := (Bool.and_eq_true_iff.mp h).2
  apply List.all_eq_true.mpr
  intro c mem
  have ranges := List.all_eq_true.mp ok c mem
  have notPipe : c ≠ '|' := by intro eq; subst c; contradiction
  simp [hexDigit,Char.le_def,UInt32.le_iff_toNat_le] at ranges
  simp [safe,notPipe]
  omega

-- SQLite and the SDK allocate ids independently. The confirmation's
-- client tag is read from its frame, not supplied as a free journal field.
structure Session where
  name : String
  epoch : Nat
  original : Nat
  nextId : Nat
  committed : Bool
  repeatFrame : Option Choices.Input

def journalFor (x : Session) : JournalInput :=
  let path := match x.repeatFrame with
    | none => Path.initial
    | some frame => if (clientOf frame).isSome then .repeatWithClient x.nextId else .repeatWithoutClient
  ⟨x.original,x.epoch,path,x.committed⟩

def metaFor (x : Session) (c : Capture) : Metadata :=
  ⟨x.name,clientOf c.frame, (x.repeatFrame.bind clientOf).getD "",x.nextId⟩

def matchesRepeat (x : Session) (c : Capture) :=
  x.repeatFrame.all fun a => (parseGovernment a).isSome && parseGovernment a == parseGovernment c.frame

def call (x : Session) (c : Capture) (s : Send) (d : DB) := do
  guard (matchesRepeat x c)
  observedDelivery c s (journalFor x) (metaFor x c) d

def SameRequest (x : Session) (name : String) :=
  ∀ frame, x.repeatFrame = some frame → Requested frame name

theorem repeatTarget (x : Session) (c : Capture) (v : Invocation) (selected : ScopeBound c v) :
    matchesRepeat x c ↔ SameRequest x v.intent.target := by
  obtain ⟨name,w,req,_,_,_,rfl⟩ := selected
  have orig := (governmentInput ..).mpr req
  cases frame : x.repeatFrame with
  | none => simp [matchesRepeat,SameRequest,frame]
  | some f =>
    simp [matchesRepeat,SameRequest,frame,bindRequest,orig,← governmentInput]
    intro h
    simp [h]

theorem originalOwner (x : Session) (c : Capture) (v : Invocation)
    (b : Bool) :
    let m := metaFor x c
    let j := journalFor x
    let old := (saved v j m (message v b) (outcome v)).originals.head?
    old.map (·.id) = some x.original ∧ old.map (·.session) = some x.name ∧
      old.bind (·.client) = clientOf c.frame ∧
      old.bind (·.action) = (clientOf c.frame).map (fun _ => v.rid) := by
  cases path : (journalFor x).path <;>
    simp [saved,selectedRows,path,snapshot,pending,metaFor] <;> rfl

theorem governmentSession (x : Session) (c : Capture) (s : Send) (d out : DB)
    (reply : Value) (unused : Fresh (journalFor x) d) (key : hex32 c.ticket)
    (framed : FramedStart c.initial)
    (native : ∀ v, ScopeBound c v → source v ∧ Formatted v ∧
      (∀ idx hash noop, Admitted v → Government.Eligible v.native.prepare v.intent.target idx hash noop →
        v.native.acknowledgeReturned → (noop = false → v.native.returned) →
        Channel s.token [submitLabel v.intent.target,"---END---"] s.packets s.complete)) :
    let m := metaFor x c
    let j := journalFor x
    (call x c s d = some (out,some reply) ∧
      (reply.field "outcome").field "status" = .text "confirmed") ↔
    ∃ v noop, ScopeBound c v ∧ SameRequest x v.intent.target ∧ MayPoll j s ∧ Confirmed v noop ∧
      x.committed ∧ reply = envelope v j noop ∧
      out = store d (d.rows ++ [settled v j m]) (saved v j m (message v noop) (outcome v)) := by
  have h := dispatchDelivery c s (journalFor x) (metaFor x c) d out reply unused
    (hexTokenAllowed c.ticket key) framed native
  dsimp only
  constructor
  · rintro ⟨received,status⟩
    by_cases ok : matchesRepeat x c = true
    · simp [call,ok,guard] at received
      obtain ⟨v,b,bound,rest⟩ := h.mp ⟨received,status⟩
      exact ⟨v,b,bound,(repeatTarget _ _ _ bound).mp ok,rest⟩
    · simp [call,ok,guard,failure] at received
  · rintro ⟨v,b,bound,same,rest⟩
    have ok := (repeatTarget _ _ _ bound).mpr same
    simpa [call,ok,guard] using h.mpr ⟨v,b,bound,rest⟩

end Runtime.GovernmentReceipt
