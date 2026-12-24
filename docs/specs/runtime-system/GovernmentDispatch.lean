import ScopeSetup
import GovernmentFlow
import Interrupted

namespace Runtime.GovernmentReceipt
open Runtime.ChoiceScope Runtime.Choices Runtime.ChoiceOutput Runtime.Government
open Runtime.Observation Runtime.Transport Runtime.Delivery Runtime.Data

-- The capture is per original request. A repeat changes only the caller
-- metadata and the list of reads. It cannot issue a second native change.
structure Capture where
  frame : Choices.Input
  gate : Admission.AtBoundary
  initial : Start
  ticket : String
  requestId : String
  first : Option ChoiceScope.World
  last : Option ChoiceScope.World
  finished : Option Bool
  native : Native
  observations : List GovernmentRun.Attempt

def bindRequest (c : Capture) (name : String) (w : ChoiceScope.World) : Invocation :=
  ⟨c.frame,c.gate,⟨c.ticket,"change_government",name,w.owner⟩,w,c.first,c.last,c.finished,
    c.native,c.observations,c.requestId⟩

def dispatch (c : Capture) : Option Invocation := do
  let name ← parseGovernment c.frame
  guard (Admission.observed contract c.gate == .blocked false)
  let w ← ChoiceScope.prepare c.initial
  guard (name.toList.all safe)
  return bindRequest c name w

def ScopeBound (c : Capture) (v : Invocation) :=
  ∃ name w, Requested c.frame name ∧ Admission.expected contract c.gate = .blocked false ∧
    Prepared c.initial w ∧ Allowed name ∧ v = bindRequest c name w

theorem governmentDispatch (c : Capture) (v : Invocation) (framed : FramedStart c.initial) :
    dispatch c = some v ↔ ScopeBound c v := by
  simp only [dispatch,ScopeBound,Bind.bind,Option.bind_eq_some_iff,governmentInput,
    prepareExact _ _ framed,Admission.decisionExact _ governmentMember,beq_iff_eq,guard,Allowed]
  by_cases pass : Admission.expected contract c.gate = .blocked false
  · simp [pass] <;> grind
  · simp [pass,failure]

def nativeTrace (v : Invocation) (sameTicket : Bool) : List Effect :=
  if permitted v then effects v.native.prepare v.intent.target sameTicket v.native.returned else []

theorem sentOnlyOnce (v : Invocation) (sameTicket : Bool) (hash : Int) :
    (Effect.change hash ∈ nativeTrace v sameTicket ↔
      Admitted v ∧ sameTicket = false ∧ ∃ idx, Eligible v.native.prepare v.intent.target idx hash false) ∧
    (Effect.consider ∈ nativeTrace v sameTicket ↔
      Admitted v ∧ sameTicket = false ∧ ∃ idx h noop, Eligible v.native.prepare v.intent.target idx h noop ∧
        (noop ∨ v.native.returned)) ∧ (nativeTrace v sameTicket).Nodup := by
  simp only [nativeTrace,← governmentAdmission]
  cases pass : permitted v with
  | false => simp
  | true =>
    simp only [↓reduceIte,true_and]
    exact nativeEffects _ _ _ _ _

-- No assertion of confirmation is permitted merely because Lua printed OK.
def submitLabel (name : String) := "OK:CHOICE_REQUESTED|change_government|" ++ name

structure Send where
  token : String
  packets : List Transport.Packet
  complete : Bool

def ack (s : Send) (name : String) :=
  runPackets s.token s.packets == some [submitLabel name]

theorem issuedReply (s : Send) (name : String)
    (framed : Channel s.token [submitLabel name,"---END---"] s.packets s.complete) :
    ack s name = s.complete := by
  have diff : submitLabel name ≠ "---END---" := by
    intro eq
    have len := congrArg (fun x : String => x.toList.length) eq
    simp [submitLabel] at len
  cases h : s.complete <;> simp [ack,channelExact _ _ _ _ framed,h,diff]

def confirmationRoute (j : JournalInput) (v : Invocation) (s : Send) :=
  match j.path with
  | .initial => ack s v.intent.target
  | .repeatWithoutClient | .repeatWithClient _ => true

def observedDelivery (c : Capture) (s : Send) (j : JournalInput) (m : Metadata) (d : DB) := do
  let v ← dispatch c
  guard (confirmationRoute j v s)
  deliverResponse v j m d

def MayPoll (j : JournalInput) (s : Send) :=
  match j.path with
  | .initial => s.complete = true
  | .repeatWithoutClient | .repeatWithClient _ => True

theorem dispatchDelivery (c : Capture) (s : Send) (j : JournalInput) (m : Metadata) (d out : DB)
    (reply : Value) (unused : Fresh j d) (key : Allowed c.ticket) (framed : FramedStart c.initial)
    (native : ∀ v, ScopeBound c v → source v ∧ Formatted v ∧
      (∀ idx hash noop, Admitted v → Eligible v.native.prepare v.intent.target idx hash noop →
        v.native.acknowledgeReturned → (noop = false → v.native.returned) →
      Channel s.token [submitLabel v.intent.target,"---END---"] s.packets s.complete)) :
    (observedDelivery c s j m d = some (out,some reply) ∧
      (reply.field "outcome").field "status" = .text "confirmed") ↔
    ∃ v noop, ScopeBound c v ∧ MayPoll j s ∧ Confirmed v noop ∧ j.committed ∧
      reply = envelope v j noop ∧
      out = store d (d.rows ++ [settled v j m]) (saved v j m (message v noop) (outcome v)) := by
  simp only [← governmentDispatch c _ framed]
  cases h : dispatch c with
  | none => simp [observedDelivery,h]
  | some v =>
    have bound := (governmentDispatch c v framed).mp h
    obtain ⟨wire,digits,ackFrame⟩ := native v bound
    have ticket : Allowed v.intent.token := by
      obtain ⟨_,_,_,_,_,_,rfl⟩ := bound
      exact key
    have effect := governmentFlow v j m d out reply unused ticket wire digits
    by_cases success : ∃ noop, Confirmed v noop
    · obtain ⟨noop,yes⟩ := success
      have calls := governmentCalls v ticket wire noop ((governmentResult v ticket wire noop).mpr yes)
      obtain ⟨admit,idx,hash,ready,_,r,_,_,_,effective⟩ := yes
      have returned : noop = false → v.native.returned := by
        have auth := effective.2.2.1
        simp [Matches,link] at auth
        grind
      have packet := ackFrame idx hash noop admit ready calls.2.1 returned
      have yes : confirmationRoute j v s = true ↔ MayPoll j s := by
        cases k : j.path <;> simp [confirmationRoute,k,MayPoll,issuedReply _ _ packet]
      by_cases ok : confirmationRoute j v s = true
      · simpa [observedDelivery,h,ok,guard,yes.mp ok] using effect
      · simp [observedDelivery,h,ok,mt yes.mpr ok,guard,failure]
    · have no (b : Bool) : ¬ Confirmed v b := fun proof => success ⟨b,proof⟩
      by_cases ok : confirmationRoute j v s = true
      · simpa [observedDelivery,h,ok,guard,no] using effect
      · simp [observedDelivery,h,ok,no,guard,failure]

end Runtime.GovernmentReceipt
