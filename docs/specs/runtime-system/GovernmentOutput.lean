import GovernmentSession
import WireEnvelope

namespace Runtime.GovernmentReceipt
open Runtime.Data Runtime.ChoiceOutput Runtime.Government Runtime.Observation

theorem positiveInterval (v : Invocation) (noop : Bool) (ok : Started v noop) :
    1 ≤ v.native.prepare.turn.getD 0 + v.native.prepare.duration.getD 0 ∧
    1 ≤ v.native.prepare.duration.getD 0 := by
  obtain ⟨_,idx,hash,ready,_,r,_,_,_,h⟩ := ok
  have notSame : noop = false := h.2.2.2.2.2.2.2.1
  have duration : 0 < v.native.prepare.duration.getD 0 := h.2.2.2.2.2.2.2.2.2.1
  obtain ⟨_,_,_,_,_,_,_,_,_,_,_,cases⟩ := ready
  rcases cases with ⟨wrong,_⟩ | ⟨_,_,_,_,_,_,_,_,_,turn,_,known,_,pos,_⟩
  · grind
  simp only [known,Option.getD_some]
  omega

theorem transitionOutput (v : Invocation) (finish duration : Int)
    (endPos : 1 ≤ finish) (remaining : 1 ≤ duration) :
    Data.governmentStarted (transitionData v finish duration) = true := by
  apply (validTransition _).mpr
  exact ⟨rfl,rfl,rfl,rfl,rfl,rfl,rfl,⟨finish,rfl,endPos⟩,⟨duration,rfl,remaining⟩⟩

-- _finish_request tests the full predicate on ResultText, not just
-- a string comparison against the label in the Lua output.
theorem phasePreserved (v : Invocation) (key : Allowed v.intent.token) (wire : source v)
    (digits : Formatted v) (s : String) (noop : Bool) (text : String) (body : Value)
    (result : completed v = some (s,noop,text,body)) :
    body.field "status" = .text s ∧ body.field "kind" = .text "action" ∧
      (body.field "data").field "request_id" = .text v.rid ∧
      (Data.governmentStarted body ↔ s = "started") := by
  have h := completedOrigin _ _ _ _ _ result
  rcases decisionPayload _ key wire digits s noop h with ⟨rfl,ok⟩ | ⟨rfl,t,ok⟩
  · rw [result] at ok
    cases ok
    refine ⟨rfl,rfl,rfl,?_⟩
    change false = true ↔ "confirmed" = "started"
    decide
  · rw [result] at ok
    cases ok
    obtain ⟨endPos,remaining⟩ := positiveInterval v noop ((governmentStarted v key wire noop).mp h)
    exact ⟨rfl,rfl,rfl,iff_of_true (transitionOutput v _ _ endPos remaining) rfl⟩


open Runtime.Delivery Runtime.WireEnvelope

-- The exact content and structuredContent given to the SDK must agree
-- with the stored JSON receipt, including the original action id.
theorem sdkJournalAgreement (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (unused : Fresh j d) (key : Allowed v.intent.token) (wire : source v)
    (digits : Formatted v) (s : String) (noop : Bool) (text : String) (body : Value)
    (result : completed v = some (s,noop,text,body)) (commit : j.committed) :
    ∃ out fields stored,
      deliverResponse v j m d = some (out,some fields) ∧
      out.delivery (newest j) = some stored ∧
      encode text (fun t => t) (some body) (some (newest j)) =
        .structured [.object [("type",.text "text"),("text",.text stored.result)]] fields ∧
      stored.outcome = some body ∧ body.field "status" = .text s ∧
      (body.field "data").field "request_id" = .text v.rid ∧
      (Data.governmentStarted body ↔ s = "started") := by
  have tx := deliveredBody v j m d unused s noop text body result
  rw [ite_eq_left commit] at tx
  obtain ⟨phase,_,rid,started⟩ := phasePreserved v key wire digits s noop text body result
  refine ⟨_,_,saved v j m text body,tx,?_,structuredReceipt _ _ _,rfl,phase,rid,started⟩
  simp [store,saved]

theorem failedDeliveryRetains (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (unused : Fresh j d) (s : String) (noop : Bool) (text : String) (body : Value)
    (result : completed v = some (s,noop,text,body)) (failure : j.committed = false) :
    deliverResponse v j m d = some (readyDB v j m d,none) ∧
      (readyDB v j m d).delivery (newest j) = none := by
  exact ⟨by simpa [failure] using deliveredBody v j m d unused s noop text body result,unused.2.2⟩

end Runtime.GovernmentReceipt
