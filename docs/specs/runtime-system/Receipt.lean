import Decoded

namespace Runtime.Data
open Runtime.Effects

theorem positiveExact (v : Value) (lo : Int) :
    atLeast v lo = true ↔ ∃ n : Int, v = .integer n ∧ lo ≤ n := by
  cases v <;> simp [atLeast,Value.isInt,Value.number] <;> grind

theorem boundedExact (v : Value) :
    bounded v = true ↔ ∃ n : Int, v = .integer n ∧ 1 ≤ n ∧ n ≤ 9223372036854775807 := by
  cases v <;> simp [bounded,atLeast,Value.isInt,Value.number] <;> grind

theorem integerKey (x : Value) (n : Int) (h : key x = .integer n) :
    x.isObject = true := by
  cases x <;> simp [key,Value.field,Value.isObject] at *

-- A relational specification independent of the accumulator and loop.
-- The whole list of keys is strictly increasing and its final element is
-- the returned integer. The initial predecessor also handles the empty case.
def Ordered (prev : Int) (rows : List Value) (last : Int) : Prop :=
  ∃ keys : List Int, rows.map key = keys.map Value.integer ∧
    (prev :: keys).Pairwise (· < ·) ∧ (prev :: keys).getLast? = some last

theorem orderedStep (prev : Int) (x : Value) (xs : List Value) (last : Int) :
    Ordered prev (x :: xs) last ↔
      ∃ n, key x = .integer n ∧ prev < n ∧ Ordered n xs last := by
  constructor
  · rintro ⟨ns, fields, inc, final⟩
    cases ns with
    | nil => simp at fields
    | cons n ns =>
      obtain ⟨eq,tail⟩ := List.cons.inj fields
      obtain ⟨less,rest⟩ := List.pairwise_cons.mp inc
      exact ⟨n,eq,less n (by simp),ns,tail,rest,by simpa using final⟩
  · rintro ⟨n,eq,less,ns,tail,rest,final⟩
    refine ⟨n :: ns, by simp [eq,tail],List.pairwise_cons.mpr ⟨?_,rest⟩,by simpa using final⟩
    intro k hk
    rcases List.mem_cons.mp hk with rfl | h
    · exact less
    · exact Int.lt_trans less ((List.pairwise_cons.mp rest).1 k h)

theorem scanExact (prev : Int) (rows : List Value) (last : Int) :
    scan prev rows = some last ↔ Ordered prev rows last := by
  induction rows generalizing prev with
  | nil => simp [scan,Ordered]
  | cons x xs ih =>
    rw [scan,orderedStep]
    split
    · rename_i failed
      simp only [reduceCtorEq, false_iff]
      rintro ⟨n,eq,less,_⟩
      have yes := (positiveExact _ (prev + 1)).mpr ⟨n, eq, by omega⟩
      simp [yes,integerKey x n eq] at failed
    · rename_i ok
      simp [positiveExact] at ok
      obtain ⟨_,n,eq,le⟩ := ok
      rw [ih,eq]
      simp [Value.number,show prev < n by omega]

def Receipt (v : Value) (n : Int) : Prop :=
  key v = .integer n ∧ 1 ≤ n ∧ n ≤ 9223372036854775807 ∧
  (v.field "requests").isArray = true ∧ (v.field "requests").items ≠ [] ∧
  (v.field "result").isText = true ∧ (v.field "tool").isText = true ∧
  Ordered 0 (v.field "requests").items n

theorem validExact (v : Value) :
    valid v = true ↔ ∃ n, Receipt v n := by
  unfold valid
  constructor
  · intro h
    split at h
    · contradiction
    rename_i head
    simp [boundedExact] at head
    obtain ⟨_,n,keyEq,lo,hi⟩ := head
    simp only [keyEq,Value.number] at h
    split at h
    · contradiction
    rename_i fields
    simp at fields
    cases eq : scan 0 (v.field "requests").items with
    | none => simp [eq] at h
    | some last =>
      simp [eq] at h
      exact ⟨n,keyEq,lo,hi,fields.1.1,fields.1.2,fields.2,h.2,
        (scanExact ..).mp (h.1 ▸ eq)⟩
  · rintro ⟨n,eq,lo,hi,arr,ne,result,tool,rows⟩
    have positive := (boundedExact _).mpr ⟨n,eq,lo,hi⟩
    have obj := integerKey v n eq
    simp only [obj,positive,Bool.not_true,Bool.or_false,Bool.false_eq_true,ite_false]
    simp [arr,ne,result,tool,(scanExact ..).mpr rows,eq,Value.number]

theorem readExact (id : Nat) (raw : Option Value) :
    read id raw = true ↔ ∃ v, raw = some v ∧ Receipt v id := by
  cases raw with
  | none => simp [read]
  | some v =>
    simp only [read,Bool.and_eq_true,beq_iff_eq,validExact,Option.some.injEq,exists_eq_left']
    constructor
    · rintro ⟨⟨n,valid⟩,eq⟩
      rw [valid.1] at eq
      change n = (id : Int) at eq
      exact eq ▸ valid
    · intro valid
      exact ⟨⟨_,valid⟩, by rw [valid.1]; rfl⟩

theorem ackWireExact (id : Nat) (failed : Bool) (v : Value) :
    accepts id failed v = true ↔ failed = false ∧ explicit v = true ∧
      (v.field "kind").sameText "query" = true ∧ (v.field "status").sameText "observed" = true ∧
      (v.field "code").isNull = true ∧
      (v.field "data").field "acknowledged" = .integer id ∧ 0 < id := by
  simp [accepts,positiveExact,and_assoc]
  intro _ _ _ _ _
  constructor
  · rintro ⟨⟨n,eq,lo⟩,same⟩
    rw [eq] at same
    change n = (id : Int) at same
    subst n
    exact ⟨eq,by omega⟩
  · rintro ⟨eq,lo⟩
    exact ⟨⟨_,eq,by omega⟩,by rw [eq]; rfl⟩

theorem successExact (id wanted : Nat) :
    accepts wanted false (success id) = true ↔ id = wanted ∧ 0 < wanted := by
  rw [ackWireExact]
  change (false = false ∧ true = true ∧ true = true ∧ true = true ∧ true = true ∧
    Value.integer id = .integer wanted ∧ 0 < wanted) ↔ _
  simp
  omega

theorem refusalExact (id : Nat) : accepts id false refusal = false := by
  rfl

#print axioms boundedExact
#print axioms scanExact
#print axioms validExact
#print axioms readExact
#print axioms ackWireExact
#print axioms successExact
#print axioms refusalExact

-- A failed parse (including a duplicate key) supplies none, never a
-- successfully decoded body. The next SELECT uses the new queue head.
structure Call where
  argument : Value
  body : Nat → Option Value
  finish : EndAck

def Call.number (c : Call) := c.argument.number.toNat

def Call.attempt (c : Call) (q : List Nat) : Attempt :=
  ⟨c.number, bounded c.argument && (q.head?.any fun n => read n (c.body n)), c.finish⟩

-- Only the wire representation of an acknowledged number can clear the
-- CLI's check. Exceptions and lost replies are not successful responses.
def client (id : Nat) : Option Nat → Bool
  | none => accepts id false refusal
  | some n => accepts id false (success n)

structure Change where
  remaining : List Nat
  erased : Bool × Bool
  confirmed : Bool

def perform (q : List Nat) (c : Call) (settled : Bool) (batch : Option Nat) : Change :=
  let a := c.attempt q
  let e := endpoint q.head? a settled batch
  ⟨sqlAck q a, e.erase, client a.id e.reported⟩

-- Independent criterion. It uses the original typed argument and all rows
-- in the receipt, rather than the attempt's precomputed validity bit.
def Authorized (q : List Nat) (c : Call) : Prop :=
  ∃ n v, q.head? = some n ∧ c.argument = .integer n ∧
    c.body n = some v ∧ Receipt v n ∧ c.finish ≠ .abort

theorem authorizedExact (q : List Nat) (c : Call) :
    ((c.attempt q).durable && q.head? == some c.number) = true ↔ Authorized q c := by
  cases q with
  | nil => simp [Authorized,Attempt.durable,Call.attempt]
  | cons k ks =>
    simp [Authorized,Attempt.durable,Call.attempt,boundedExact,readExact]
    constructor
    · rintro ⟨⟨⟨⟨n,arg,lo,_⟩,v,body,receipt⟩,finish⟩,keyEq⟩
      have eq : k = n.toNat := by simpa [Call.number,arg,Value.number] using keyEq
      have same : (k : Int) = n := by omega
      exact ⟨same.symm ▸ arg,v,body,receipt,finish⟩
    · rintro ⟨arg,v,body,receipt,finish⟩
      exact ⟨⟨⟨⟨k,arg,receipt.2.1,receipt.2.2.1⟩,v,body,receipt⟩,finish⟩,
             by simp [Call.number,arg,Value.number]⟩

theorem ackFromValues (q : List Nat) (c : Call) (unique : q.Nodup)
    (settled : Bool) (batch : Option Nat) :
    let result := perform q c settled batch
    (result.confirmed = true ↔ Authorized q c ∧ c.finish = .returned) ∧
    (Authorized q c → result.remaining = q.tail ∧
       result.erased = (settled && batch == q.head?, settled && batch == q.head?)) ∧
    (¬ Authorized q c → result.remaining = q ∧ result.erased = (false,false)) := by
  simp only [perform,sqlToQueue _ _ unique,queueExact,transactionExact]
  have eq : (c.attempt q).id = c.number := rfl
  have done : (c.attempt q).finish = c.finish := rfl
  rw [eq,done]
  by_cases h : Authorized q c
  · have yes := (authorizedExact q c).mpr h
    have keyEq := eq_of_beq (Bool.and_eq_true_iff.mp yes).2
    have pos : 0 < c.number := by
      obtain ⟨n,v,_,arg,_,receipt,_⟩ := h
      have lo := receipt.2.1
      simp [Call.number,arg,Value.number]
      omega
    have committed := (Bool.and_eq_true_iff.mp yes).1
    cases phase : c.finish <;> simp [committed,h,client,refusalExact,successExact,pos,keyEq]
  · have no := Bool.eq_false_iff.mpr (fun eq => h ((authorizedExact q c).mp eq))
    simp [no,h,client,refusalExact]

-- Specialize the arbitrary catalog trace to ACK steps evaluated afresh.
-- Removal is impossible for any sequence omitting a valid ACK of this id.
def process (q : List Nat) : List Call → List Nat
  | [] => q
  | c :: cs => process (perform q c false none).remaining cs

theorem badCallsRetain (id : Nat) (qs : List Nat) (cs : List Call)
    (unique : (id :: qs).Nodup)
    (bad : ∀ c ∈ cs, c.argument ≠ .integer id ∨
        (¬ ∃ v, c.body id = some v ∧ Receipt v id) ∨ c.finish = .abort) :
    process (id :: qs) cs = id :: qs := by
  induction cs with
  | nil => rfl
  | cons c cs ih =>
    have no : ¬ Authorized (id :: qs) c := by
      rintro ⟨n,v,head,arg,body,valid,finish⟩
      simp at head
      subst n
      rcases bad c (by simp) with a | b | f
      · exact a arg
      · exact b ⟨v,body,valid⟩
      · exact finish f
    rw [process,((ackFromValues _ _ unique false none).2.2 no).1]
    exact ih (fun x h => bad x (by simp [h]))

#print axioms authorizedExact
#print axioms ackFromValues
#print axioms badCallsRetain

-- Replace abstract Attempt.valid at every catalog position by evaluation
-- of the actual decoded values at that position, relative to the current
-- SQL head. No assumption that an ACK targets the right row.
structure Invocation where
  base : Boundary
  input : Call

def Invocation.bind (x : Invocation) (q : List Nat) : Boundary :=
  { x.base with facts := {x.base.facts with attempt := x.input.attempt q} }

def bindTrace (q : List Nat) : List Invocation → List Boundary
  | [] => []
  | x :: xs => let b := x.bind q; b :: bindTrace (b.transition q) xs

theorem decodedTrace (q : List Nat) (xs : List Invocation)
    (unique : q.Nodup) (sorted : q.Pairwise (· < ·)) :
    let bs := bindTrace q xs
    Effects.replay q bs = Effects.policy q bs ∧ (Effects.replay q bs).2.Nodup ∧
      (Effects.replay q bs).2.Pairwise (· < ·) :=
  ⟨(receiptTrace q _ unique).1,(receiptTrace q _ unique).2,traceOrdered q _ sorted⟩

def Invocation.misses (id : Nat) (x : Invocation) : Prop :=
  x.base.contract.val.kind = .ack →
    x.input.argument ≠ .integer id ∨
    (¬ ∃ v, x.input.body id = some v ∧ Receipt v id) ∨ x.input.finish = .abort

theorem retainedOne (q : List Nat) (x : Invocation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q) (miss : x.misses id) :
    id ∈ (x.bind q).transition q := by
  apply arrivalsKeep
  split
  · rename_i ack
    have bad := miss (by simpa [Invocation.bind] using ack)
    change id ∈ (perform q x.input false none).remaining
    have spec := ackFromValues q x.input unique false none
    by_cases h : Authorized q x.input
    · rw [(spec.2.1 h).1]
      obtain ⟨n,v,head,arg,body,valid,finish⟩ := h
      cases q with
      | nil => simp at present
      | cons k ks =>
        simp at head
        subst n
        rcases List.mem_cons.mp present with eq | mem
        · subst k
          rcases bad with wrong | invalid | abort
          · exact (wrong arg).elim
          · exact (invalid ⟨v,body,valid⟩).elim
          · exact (finish abort).elim
        · exact mem
    · rw [(spec.2.2 h).1]
      exact present
  · exact present

theorem retainedDecoded (q : List Nat) (xs : List Invocation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q) (bad : ∀ x ∈ xs, x.misses id) :
    id ∈ (Effects.replay q (bindTrace q xs)).2 := by
  induction xs generalizing q with
  | nil => exact present
  | cons x xs ih =>
    have holds := retainedOne _ x _ unique present (bad x (by simp))
    exact ih _ (nextReceipt (x.bind q) q unique).2 holds (fun y hy => bad y (by simp [hy]))

theorem typedBarrier (q : List Nat) (xs : List Invocation) (id : Nat)
    (unique : q.Nodup) (present : id ∈ q) (bad : ∀ x ∈ xs, x.misses id)
    (next : Boundary) (write : next.contract.val.kind = .write) :
    Admission.observed next.contract.val (next.input (Effects.replay q (bindTrace q xs)).2) = .blocked true :=
  unacknowledgedBlocks _ [] id (retainedDecoded q xs id unique present bad)
    (by simp) next write

#print axioms decodedTrace
#print axioms retainedOne
#print axioms retainedDecoded
#print axioms typedBarrier

-- Read recovery is allowed to use only the unique action row in the
-- current session. The stored key is checked against the action owner
-- captured BEFORE the query, not a freshly selected row.
def BoundQuery (encode : Value → String) (q : Query) (v : Value) : Prop :=
  (∃ n, Receipt v n) ∧
  (v.field "tool").sameText q.tool ∧
  (v.field "checkpoint_recovery").isFlag false ∧
  (v.field "retirement_reason").isNull ∧
  (∃ row n, originals q v = [row] ∧ q.number = .integer n ∧
    1 ≤ n ∧ (key row).number = n ∧ (row.field "session_id").sameText q.session) ∧
  explicit (v.field "outcome") ∧
  ((v.field "outcome").field "kind").sameText "query" ∧
  encode (((v.field "outcome").field "data").field "action_confirmation") = encode q.memory

theorem originalExact (rows : List Value) (q : Query) :
    ((atLeast q.number 1 = true ∧ rows.length = 1 ∧
       (key (rows.headD .null)).number = q.number.number ∧
       ((rows.headD .null).field "session_id").sameText q.session) ↔
     ∃ row n, rows = [row] ∧ q.number = .integer n ∧ 1 ≤ n ∧
       (key row).number = n ∧ (row.field "session_id").sameText q.session) := by
  constructor
  · rintro ⟨h,len,eq,session⟩
    obtain ⟨n,arg,pos⟩ := (positiveExact ..).mp h
    obtain ⟨row,rfl⟩ := List.length_eq_one_iff.mp len
    exact ⟨row,n,rfl,arg,pos,by simpa [arg,Value.number] using eq,session⟩
  · rintro ⟨row,n,rfl,arg,pos,eq,session⟩
    exact ⟨(positiveExact ..).mpr ⟨n,arg,pos⟩,rfl,by rw [arg]; exact eq,session⟩

theorem queryBindingExact (encode : Value → String) (q : Query) (v : Value) :
    matchesQuery encode q v = true ↔ BoundQuery encode q v := by
  unfold BoundQuery
  rw [← validExact,← originalExact]
  simp [matchesQuery]
  grind


-- Check the original identifier and the affirmative evidence, distinguishing
-- literal JSON true/false from 1/0 even in the no-op branch.
def Transition (v : Value) : Prop :=
  let d := v.field "data"
  (v.field "kind").sameText "action" ∧ (v.field "status").sameText "started" ∧
  (v.field "code").isNull ∧ d.isObject ∧ (d.field "action").sameText "change_government" ∧
  d.field "submitted" = .flag true ∧ (d.field "target").isText ∧
  (∃ n : Int, d.field "anarchy_until" = .integer n ∧ 1 ≤ n) ∧
  (∃ n : Int, d.field "remaining" = .integer n ∧ 1 ≤ n)

def Confirmation (action : String) (v : Value) : Prop :=
  let d := v.field "data"
  action.toList.length = 32 ∧
  (∀ c ∈ action.toList, ('0' ≤ c ∧ c ≤ '9') ∨ ('a' ≤ c ∧ c ≤ 'f')) ∧
  explicit v ∧ (v.field "code").isNull ∧ v.isObject ∧
  (v.field "kind").sameText "action" ∧ ((v.field "status").sameText "confirmed" ∨ Transition v) ∧
  d.isObject ∧ (d.field "request_id").sameText action ∧
  (d.field "submitted" = .flag true ∨
    (d.field "submitted" = .flag false ∧ d.field "noop" = .flag true))

theorem isFlagExact (v : Value) (b : Bool) : v.isFlag b = true ↔ v = .flag b := by
  cases v <;> simp [Value.isFlag]

theorem validTransition (v : Value) :
    governmentStarted v = true ↔ Transition v := by
  simp [governmentStarted,Transition,isFlagExact,positiveExact,and_assoc]

theorem confirmationExact (action : String) (v : Value) :
    memoryValid action v = true ↔ Confirmation action v := by
  have nonempty (len : action.toList.length = 32) : action ≠ "" := by
    rintro rfl
    contradiction
  simp [Confirmation,memoryValid,confirmed,hex32,hexDigit,isFlagExact,validTransition]
  grind

theorem evidenceBeforeAck (encode : Value → String) (q : Query) (v : Value)
    (settled saved returned : Bool) (id : Int) :
    Event.send id ∈ recover encode q v settled saved returned ↔
      Confirmation q.action q.memory ∧ settled ∧ saved ∧ (q.tool = "get_units" ∨ q.tool = "get_cities") ∧
      BoundQuery encode q v ∧ (key v).number = id ∧
      (recover encode q v settled saved returned).take 2 = [.save,.remember] := by
  rw [← queryBindingExact, ← confirmationExact]
  cases returned <;> simp [recover] <;> split <;> simp_all <;> grind

theorem noPrematureClear (encode : Value → String) (q : Query) (v : Value)
    (settled saved returned : Bool) :
    Event.clear ∈ recover encode q v settled saved returned ↔
    returned ∧ Event.send (key v).number ∈ recover encode q v settled saved returned := by
  cases returned <;> simp [recover] <;> split <;> simp_all <;> grind

#print axioms confirmationExact
#print axioms originalExact
#print axioms queryBindingExact
#print axioms evidenceBeforeAck
#print axioms noPrematureClear

def SafeTokens (r : Value) : Prop :=
  let ks := (tokens r).items.map stringKey
  (tokens r).isArray ∧ (∀ k ∈ ks, ∃ s, k = some s ∧ hex32 s) ∧
    ks.Nodup ∧ stringKey (r.field "client_request_id") ∉ ks

theorem safeOwnersExact (r : Value) : safeOwners r = true ↔ SafeTokens r := by
  simp [safeOwners, SafeTokens, and_assoc]
  intro _
  have h (k : Option String) : k.any hex32 = true ↔ ∃ s, k = some s ∧ hex32 s := by
    cases k <;> simp
  simp [h]

def WriteRow (encode : Bool → Value → String) (w : Write) (row : Value) : Prop :=
  let first := (row.field "client_request_id").sameText w.token
  let fold := !first && w.route == "purchase_item"
  (row.field "session_id").sameText w.session ∧ (row.field "tool").sameText w.route ∧
    (row.field "arguments").isObject ∧
    (first ∨ w.route = "purchase_item" ∨ w.route = "purchase_tile") ∧
    encode fold w.arguments = encode fold (row.field "arguments")

def BoundWrite (encode : Bool → Value → String) (w : Write) (v : Value) : Prop :=
  hex32 w.token ∧ (∃ n, Receipt v n) ∧
  (∀ r ∈ (v.field "requests").items, SafeTokens r) ∧
  ∃ r, writeOwners w v = [r] ∧ WriteRow encode w r

theorem writeOwnerExact (encode : Bool → Value → String) (w : Write) (v : Value) :
    writeCheck encode w v = true ↔ BoundWrite encode w v := by
  unfold BoundWrite
  rw [← validExact]
  unfold writeCheck
  generalize writeOwners w v = found
  cases found with
  | nil => simp
  | cons r rs =>
    cases rs with
    | cons => simp
    | nil =>
      simp [safeOwnersExact,WriteRow]
      grind

theorem writeSendExact (encode : Bool → Value → String) (w : Write) (v : Value)
    (suffix saved : Bool) (id : Int) :
    Event.send id ∈ writeRecovery encode w v suffix saved ↔
    BoundWrite encode w v ∧ suffix ∧ saved ∧ (key v).number = id ∧
    (writeRecovery encode w v suffix saved).take 2 = [.save,.remember] := by
  rw [← writeOwnerExact]
  simp [writeRecovery]
  split <;> simp_all <;> grind

-- Between reading status and sending an ACK a lower id can become the
-- head. SQL must not remove that new head or report this stale ACK as valid.
theorem staleWriteRetains (encode : Bool → Value → String) (w : Write) (v : Value)
    (suffix saved : Bool) (id front : Nat) (rest : List Nat) (c : Call)
    (sent : Event.send id ∈ writeRecovery encode w v suffix saved)
    (arg : c.argument = .integer id) (different : id ≠ front)
    (unique : (front :: rest).Nodup) :
    let change := perform (front :: rest) c false none
    BoundWrite encode w v ∧ change.remaining = front :: rest ∧
      change.erased = (false,false) ∧ change.confirmed = false := by
  have no : ¬ Authorized (front :: rest) c := by
    rintro ⟨n,_,head,arg',_⟩
    simp at head
    grind
  have step := ackFromValues _ c unique false none
  exact ⟨((writeSendExact ..).mp sent).1, (step.2.2 no).1, (step.2.2 no).2,
    Bool.eq_false_iff.mpr fun ok => no (step.1.mp ok).1⟩

-- If the read body is still at the head and the commit succeeds, a
-- lost response changes only the client's knowledge, not the queue.
theorem currentWriteCommits (encode : Bool → Value → String) (w : Write) (v : Value)
    (suffix saved : Bool) (id : Nat) (rest : List Nat) (c : Call)
    (sent : Event.send id ∈ writeRecovery encode w v suffix saved)
    (arg : c.argument = .integer id) (current : c.body id = some v) (commit : c.finish ≠ .abort)
    (unique : (id :: rest).Nodup) :
    let change := perform (id :: rest) c false none
    BoundWrite encode w v ∧ saved ∧ change.remaining = rest ∧
      (change.confirmed = true ↔ c.finish = .returned) := by
  obtain ⟨bound,_,ok,keyEq,_⟩ := (writeSendExact ..).mp sent
  obtain ⟨n,valid⟩ := bound.2.1
  rw [valid.1] at keyEq
  change n = (id : Int) at keyEq
  have yes : Authorized (id :: rest) c := ⟨id,v,rfl,arg,current,keyEq ▸ valid,commit⟩
  have step := ackFromValues _ c unique false none
  exact ⟨bound,ok,(step.2.1 yes).1,step.1.trans (and_iff_right yes)⟩

#print axioms currentWriteCommits
#print axioms safeOwnersExact
#print axioms writeOwnerExact
#print axioms writeSendExact
#print axioms staleWriteRetains
end Runtime.Data
