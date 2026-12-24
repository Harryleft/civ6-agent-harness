import GovernmentReply

namespace Runtime.GovernmentReceipt
open Runtime.Choices Runtime.Government Runtime.ChoiceOutput Runtime.Delivery Runtime.Data

def completed (v : Invocation) : Option (String × Bool × String × Value) := do
  guard (permitted v)
  let (_,_,noop) ← preflight v.native.prepare v.intent.target
  let (s,p) ← choose v.intent v.scope v.reads
  let (text,body) ← response v s p
  return (s,noop,text,body)

theorem completedOrigin (v : Invocation) (s : String) (noop : Bool) (text : String) (body : Value)
    (h : completed v = some (s,noop,text,body)) : run v = some (s,noop) := by
  simp only [completed,Bind.bind,Option.bind_eq_some_iff,pure,Option.some.injEq,Prod.mk.injEq] at h
  obtain ⟨x,pass,y,ready,choice,chosen,_,_,rfl,rfl,_,_⟩ := h
  simp [run,← (choiceOrigin ..).1,pass,ready,chosen]

theorem decisionPayload (v : Invocation) (key : Allowed v.intent.token) (wire : source v)
    (digits : Formatted v) (s : String) (noop : Bool) (decided : run v = some (s,noop)) :
    (s = "confirmed" ∧ completed v = some (s,noop,message v noop,outcome v)) ∨
    (s = "started" ∧ ∃ text, completed v = some (s,noop,text,
      transitionData v (v.native.prepare.turn.getD 0 + v.native.prepare.duration.getD 0)
        (v.native.prepare.duration.getD 0))) := by
  simp only [run,← (choiceOrigin ..).1,Bind.bind,Option.bind_eq_some_iff,
    Option.map_eq_some_iff,pure,Option.some.injEq,Prod.mk.injEq] at decided
  obtain ⟨_,pass,⟨idx,hash,same⟩,ready,_,⟨⟨phase,p⟩,chosen,rfl⟩,rfl,rfl⟩ := decided
  have allowed : permitted v = true := by
    by_cases h : permitted v = true
    · exact h
    · simp [guard,h,failure] at pass
  have target := ((governmentAdmission v).mp allowed).2.2.2.2.1
  have data := selectedPayload v idx hash same ((governmentPreflight ..).mp ready)
    key target wire digits phase p chosen
  rcases data with ⟨yes,payload⟩ | ⟨yes,ending,_,payload⟩
  · exact .inl ⟨yes,by simp [completed,pass,ready,chosen,payload]⟩
  · refine .inr ⟨yes,"GOVERNMENT_CHANGE_STARTED|" ++ detailText v.intent.target p.finish p.duration,?_⟩
    rw [ending] at payload
    simp [completed,pass,ready,chosen,payload,Observation.link]

-- Only the branch that obtained evidence and invokes journal.deliver.
-- None means that the caller must handle a different branch. On SQL
-- failure the record survives and no successful envelope escapes.
def deliverResponse (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB) :
    Option (DB × Option Value) := do
  let (phase,noop,text,body) ← completed v
  let db ← beforeDelivery v j m d m.untaggedId (phase == "started")
  let (new,ok) := transaction { command v j db noop with result := text, outcome := some body } db
  return (new,if ok then some (.object [("result",.text text),("outcome",body),
    ("runtime_receipt",.integer (newest j))]) else none)

theorem deliveredBody (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (unused : Fresh j d) (s : String) (noop : Bool) (text : String) (body : Value)
    (h : completed v = some (s,noop,text,body)) :
    deliverResponse v j m d = some (if j.committed then
      (store d (d.rows ++ [settled v j m]) (saved v j m text body),
       some (.object [("result",.text text),("outcome",body),("runtime_receipt",.integer (newest j))]))
      else (readyDB v j m d,none)) := by
  have tx := governmentTransaction v j m d text body unused
  simp only [command] at tx
  simp only [deliverResponse,h,deliveryPrepared,Bind.bind,Option.bind_some,command,tx]
  cases hc : j.committed <;>
    rfl

theorem governmentEvidence (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (unused : Fresh j d) (key : Allowed v.intent.token) (wire : source v) (digits : Formatted v) :
    deliverResponse v j m d = none ↔ ∀ noop, ¬ Confirmed v noop ∧ ¬ Started v noop := by
  rw [← noDecision v key wire]
  cases eq : run v with
  | none =>
    cases h : completed v with
    | none => simp [deliverResponse,h]
    | some r =>
      obtain ⟨s,n,t,b⟩ := r
      rw [completedOrigin v s n t b h] at eq
      contradiction
  | some r =>
    obtain ⟨s,n⟩ := r
    rcases decisionPayload v key wire digits s n eq with ⟨_,ok⟩ | ⟨_,_,ok⟩ <;>
      simp [deliveredBody v j m d unused _ _ _ _ ok]

theorem governmentFlow (v : Invocation) (j : JournalInput) (m : Metadata) (d out : DB)
    (reply : Value) (unused : Fresh j d) (key : Allowed v.intent.token)
    (wire : source v) (digits : Formatted v) :
    (deliverResponse v j m d = some (out,some reply) ∧
      (reply.field "outcome").field "status" = .text "confirmed") ↔
      ∃ noop, Confirmed v noop ∧ j.committed ∧ reply = envelope v j noop ∧
        out = store d (d.rows ++ [settled v j m]) (saved v j m (message v noop) (outcome v)) := by
  simp only [← governmentResult v key wire]
  cases eq : run v with
  | none =>
    have no := (governmentEvidence v j m d unused key wire digits).mpr ((noDecision v key wire).mp eq)
    simp [no]
  | some r =>
    obtain ⟨s,n⟩ := r
    rcases decisionPayload v key wire digits s n eq with ⟨rfl,ok⟩ | ⟨rfl,t,ok⟩
    · rw [deliveredBody v j m d unused _ _ _ _ ok]
      cases hc : j.committed <;> simp [envelope] <;> constructor
      · rintro ⟨⟨rfl,rfl⟩,_⟩; exact ⟨rfl,rfl⟩
      · rintro ⟨rfl,rfl⟩; exact ⟨⟨rfl,rfl⟩,rfl⟩
    · rw [deliveredBody v j m d unused _ _ _ _ ok]
      cases hc : j.committed <;> simp
      rintro rfl rfl h
      change Value.text "started" = Value.text "confirmed" at h
      exact (by decide : "started" ≠ "confirmed") (Value.text.inj h)

end Runtime.GovernmentReceipt
