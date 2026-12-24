import JournalText

namespace Runtime.GovernmentReceipt
open Runtime.Delivery

-- After _retire, the controller owns neither key. The original action
-- completed and only a repeat belongs to tracker.continued. A fresh row
-- allocated for an untagged repeat is discarded before journal.deliver.
def disposition (entered client started : Bool) : Finalize.Facts :=
  { current := true, entered := entered, external := false, audited := false,
    failed := false, counted := true, sent := true, continued := !entered, client := client,
    submitted := some true, confirmed := !started, started := started, uncertain := false,
    owned := false, owners := false, overlap := !entered, recovery := false, checkpoint := false,
    restarted := false, loading := false, other := !entered }

theorem confirmationDisposition (entered client started : Bool) :
    let facts := disposition entered client started
    Finalize.plan facts = (if entered || client then .include else .discard) ∧
    Finalize.delivers facts entered true false true ∧
    Finalize.delivers facts true entered false true = (entered || client) := by
  cases entered <;> cases client <;> cases started <;> decide

def beforeDelivery (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (untaggedId : Nat) (started : Bool) : Option DB := do
  let original ← initialSend v j m
  match j.path with
  | .initial =>
    guard (Finalize.plan (disposition true m.client.isSome started) == .include)
    return appendRows d [original]
  | path =>
    let unresolved ← Delivery.advance original j.epoch .submitting .unknown
    let (id,client) := match path with
      | .repeatWithClient k => (k,some m.retryClient)
      | _ => (untaggedId,none)
    let current := record id j.epoch m.session "change_government" (arguments v.intent.target) client
    match Finalize.plan (disposition false client.isSome started) with
    | .include => return appendRows d [unresolved,current]
    | .discard =>
      guard (remove current j.epoch false)
      return appendRows d [unresolved]
    | _ => none

theorem deliveryPrepared (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (untaggedId : Nat) (started : Bool) :
    beforeDelivery v j m d untaggedId started = some (readyDB v j m d) := by
  have send := (sendRecorded v j m).1
  have retry := (sendRecorded v j m).2
  rw [send,Option.bind_some] at retry
  cases h : j.path <;>
    simp [beforeDelivery,h,send,retry,(confirmationDisposition ..).1,readyDB,selectedRows,guard,
      remove,record,second]

end Runtime.GovernmentReceipt
