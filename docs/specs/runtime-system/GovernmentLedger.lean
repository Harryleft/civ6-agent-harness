import GovernmentDecision

namespace Runtime.GovernmentReceipt
open Runtime.Choices Runtime.Delivery Runtime.ChoiceOutput Runtime.Journal Runtime.Data

structure Metadata where
  session : String
  client : Option String
  retryClient : String
  untaggedId : Nat

def arguments (target : String) :=
  "{\"government_type\": \"" ++ String.ofList (literalBody target.toList) ++ "\"}"

def insertRequest (v : Invocation) (j : JournalInput) (m : Metadata) :=
  record j.original j.epoch m.session "change_government" (arguments v.intent.target) m.client

def initialSend (v : Invocation) (j : JournalInput) (m : Metadata) : Option Delivery.Row := do
  let r := insertRequest v j m
  let bound ← if m.client.isSome then bindAction r j.original j.epoch v.rid else some r
  Delivery.advance bound j.epoch .recorded .submitting

def pending (v : Invocation) (j : JournalInput) (m : Metadata) (s : Stage) : Delivery.Row :=
  ⟨⟨j.original,j.epoch,s,none⟩,none,m.session,"change_government",arguments v.intent.target,m.client,
    m.client.map (fun _ => v.rid),none,none,none,none⟩

theorem sendRecorded (v : Invocation) (j : JournalInput) (m : Metadata) :
    initialSend v j m = some (pending v j m .submitting) ∧
    (initialSend v j m).bind (fun r => Delivery.advance r j.epoch .submitting .unknown) =
      some (pending v j m .unknown) := by
  cases h : m.client <;> simp [initialSend,insertRequest,record,bindAction,Delivery.advance,pending,h]

def second (v : Invocation) (j : JournalInput) (m : Metadata) (id : Nat) :=
  record id j.epoch m.session "change_government" (arguments v.intent.target) (some m.retryClient)

def selectedRows (v : Invocation) (j : JournalInput) (m : Metadata) :=
  match j.path with
  | .initial => [pending v j m .submitting]
  | .repeatWithoutClient => [pending v j m .unknown]
  | .repeatWithClient id => [pending v j m .unknown,second v j m id]

def settled (v : Invocation) (j : JournalInput) (m : Metadata) :=
  { pending v j m .settled with batch := some (newest j) }

-- Unselected rows are allowed, including unknown requests of other owners.
def appendRows (d : DB) (rows : List Delivery.Row) := { d with rows := d.rows ++ rows }
def readyDB (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB) :=
  appendRows d (selectedRows v j m)

def Fresh (j : JournalInput) (d : DB) :=
  (∀ r ∈ d.rows, r.id < j.original) ∧
  (match j.path with | .repeatWithClient k => j.original < k | _ => True) ∧
  d.delivery (newest j) = none

theorem untouchedRows (c : Delivery.Batch) (take : Nat → Bool) (prior suffix : List Delivery.Row)
    (outside : ∀ r ∈ prior, take r.id = false) :
    applyRows c take (prior ++ suffix) =
      (applyRows c take suffix).map (fun rows => prior ++ rows) := by
  induction prior with
  | nil => simp
  | cons r rs ih =>
    have first := outside r (by simp)
    have next := ih (fun q h => outside q (by simp [h]))
    rw [List.cons_append,applyRows,next]
    cases eq : applyRows c take suffix <;> simp [first]

def saved (v : Invocation) (j : JournalInput) (m : Metadata) (text : String) (body : Value) : Delivery.Receipt :=
  ⟨newest j,"change_government",text,some body,
    (selectedRows v j m).map snapshot,none⟩

theorem governmentTransaction (v : Invocation) (j : JournalInput) (m : Metadata) (d : DB)
    (text : String) (body : Value) (unused : Fresh j d) :
    let db := readyDB v j m d
    transaction { command v j db false with result := text, outcome := some body } db =
      if j.committed then (store d (d.rows ++ [settled v j m]) (saved v j m text body),true)
      else (db,false) := by
  obtain ⟨old,order,vacant⟩ := unused
  let db := readyDB v j m d
  let x := { command v j db false with result := text, outcome := some body }
  have off (r : Delivery.Row) (mem : r ∈ d.rows) : x.selected r.id = false := by
    have low := old _ mem
    cases h : j.path <;> simp [x,command,h] at order ⊢ <;> omega
  have skipOther : d.rows.filter (fun r => r.batch.isNone && x.selected r.id) = [] := by
    exact List.filter_eq_nil_iff.mpr (by intro r mem; simp [off r mem])
  have originalsEq : originals x db = selectedRows v j m := by
    change (d.rows ++ selectedRows v j m).filter (fun r => r.batch.isNone && x.selected r.id) = _
    rw [List.filter_append,skipOther,List.nil_append]
    cases h : j.path <;> simp [selectedRows,x,command,h,pending,second,record]
  have skips : x.skipOK = true := by
    change (d.rows ++ selectedRows v j m).all (fun r => !r.batch.isNone || !x.selected r.id || r.roster.isNone) = true
    rw [List.all_append,Bool.and_eq_true]
    constructor
    · exact List.all_eq_true.mpr (fun r mem => by simp [off r mem])
    · cases h : j.path <;> simp [selectedRows,h,pending,second,record]
  let sel := fun n => (selectedRows v j m).any (fun r => r.id == n)
  have out (r : Delivery.Row) (mem : r ∈ d.rows) : sel r.id = false := by
    have low := old _ mem
    cases h : j.path <;> simp [sel,selectedRows,h,pending,second,record] at order ⊢ <;> omega
  have updates : applyRows x.batch sel db.rows = some (d.rows ++ [settled v j m]) := by
    change applyRows x.batch sel (d.rows ++ selectedRows v j m) = _
    rw [untouchedRows _ _ _ _ out]
    have ne (k : Nat) (h : j.path = .repeatWithClient k) : j.original ≠ k := by
      simp [h] at order
      omega
    cases h : j.path with
    | initial | repeatWithoutClient =>
      simp [x,command,sel,selectedRows,h,pending,applyRows,write,settled,newest]
    | repeatWithClient k =>
      simp [x,command,sel,selectedRows,h,pending,second,record,applyRows,write,remove,
        settled,newest,ne k h]
  have copy : receipt x db = saved v j m text body := by
    unfold receipt
    rw [originalsEq]
    rfl
  change transaction x db = _
  unfold transaction
  unfold sel at updates
  simp only [originalsEq,updates,skips,copy]
  have slot : db.delivery x.batch.key = none := vacant
  rw [slot]
  cases h : j.path <;> cases hc : j.committed <;>
    simp [x,command,selectedRows,h,pending,second,record,newest,hc,store,db,readyDB,appendRows]


-- This compares an actual response and the whole final DB, including
-- previous receipts, with the native condition at the checked read.
theorem governmentDeliveryExact (v : Invocation) (j : JournalInput) (m : Metadata)
    (d out : DB) (reply : Value) (key : Allowed v.intent.token) (wire : source v) (unused : Fresh j d) :
    published v j (readyDB v j m d) = some (out,reply) ↔
      ∃ noop, Confirmed v noop ∧ j.committed ∧
        reply = envelope v j noop ∧
        out = store d (d.rows ++ [settled v j m]) (saved v j m (message v noop) (outcome v)) := by
  simp only [← governmentResult v key wire]
  cases eq : run v with
  | none => simp [published,eq]
  | some pair =>
    obtain ⟨phase,noop⟩ := pair
    by_cases yes : phase = "confirmed"
    · subst phase
      have tx := governmentTransaction v j m d (message v noop) (outcome v) unused
      change transaction (command v j (readyDB v j m d) noop) (readyDB v j m d) = _ at tx
      cases h : j.committed <;> simp [published,eq,guard,tx,h,failure] <;> grind
    · simp [published,eq,guard,yes,failure]

end Runtime.GovernmentReceipt
