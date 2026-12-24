import Guarded

namespace Runtime.Journal
open Runtime.Data Runtime.Ingress

-- The check is per input line. A rejected prefix does not cause a valid
-- later message to be dropped, duplicated or re-ordered.
theorem forwardExact (lines : List (Option Value)) :
    forward lines = lines.filterMap parse := by
  induction lines with
  | nil => rfl
  | cons line lines ih =>
    simp only [forward,List.filterMap_cons,ih]
    cases parse line <;> rfl

theorem cleanDispatch (lines : List (Option Value)) (v : Value) :
    v ∈ forward lines ↔ some v ∈ lines ∧ Everywhere v := by
  rw [forwardExact,List.mem_filterMap]
  simp only [parsedExact]
  constructor
  · rintro ⟨_,mem,rfl,ok⟩
    exact ⟨mem,ok⟩
  · exact fun h => ⟨_,h.1,rfl,h.2⟩

theorem invalidFrame (before after : List (Option Value)) (bad : Option Value)
    (invalid : ¬ ∃ v, bad = some v ∧ Everywhere v) :
    forward (before ++ bad :: after) = forward before ++ forward after := by
  have reject : parse bad = none := by
    cases eq : parse bad with
    | none => rfl
    | some v => exact (invalid ⟨v,(parsedExact ..).mp eq⟩).elim
  simp [forwardExact,reject]

theorem resetExact (legacy : Bool) (r : Stored) :
    (reset legacy r).id = r.id ∧ (reset legacy r).epoch = r.epoch ∧
    (reset legacy r).batch = r.batch ∧
    (reset legacy r).state =
      (if legacy then if r.batch.isSome then .retired else .unknown
       else match r.state with
         | .recorded | .submitting => .unknown
         | other => other) := by
  obtain ⟨id,e,stage,batch⟩ := r
  cases legacy <;> cases stage <;> cases batch <;> exact ⟨rfl,rfl,rfl,rfl⟩

theorem migrationExact (d : Disk) :
    (migrate d).queue = d.queue ∧ (migrate d).payload = d.payload ∧
    (migrate d).rows.map Stored.id = d.rows.map Stored.id ∧
    (migrate d).rows.map Stored.epoch = d.rows.map Stored.epoch ∧
    (migrate d).rows.map Stored.batch = d.rows.map Stored.batch ∧
    (∀ n, n ∈ (migrate d).witness ↔ n ∈ d.witness ∧ ∃ r ∈ d.rows, r.id = n) := by
  simp [migrate,Function.comp_def,reset]

theorem freshExact (d : Disk) :
    ((migrate d).rows.any (fun r => decide (r.epoch ≥ (migrate d).epoch))) = false ↔
    ∀ r ∈ d.rows, r.epoch < d.epoch + 1 := by
  simp [migrate,reset]

theorem claimExact (d : Disk) (who : Nat) (fault : ClaimExit) :
    let result := claim ⟨d,none⟩ who fault
    let fresh := ∀ r ∈ d.rows, r.epoch < d.epoch + 1
    (result.2 = true ↔ fault = .normal ∧ fresh) ∧
    (result.1.disk = if fault = .rollback ∨ ¬ fresh then d else migrate d) ∧
    result.1.owner = if result.2 then some who else none := by
  simp only [claim,Option.isSome_none,Bool.false_eq_true,ite_false]
  simp only [← freshExact d]
  cases fault <;> cases (migrate d).rows.any (fun r => decide (r.epoch ≥ (migrate d).epoch)) <;> simp

theorem lockedExact (d : Disk) (owner who : Nat) (fault : ClaimExit) :
    claim ⟨d,some owner⟩ who fault = (⟨d,some owner⟩,decide (owner = who)) := by
  by_cases h : owner = who <;> simp [claim,h]

theorem claimKeeps (s : Session) (who : Nat) (fault : ClaimExit) :
    let t := (claim s who fault).1
    t.disk.queue = s.disk.queue ∧ t.disk.payload = s.disk.payload ∧
    t.disk.rows.map Stored.id = s.disk.rows.map Stored.id ∧
    t.disk.epoch ≥ s.disk.epoch := by
  obtain ⟨d,_|owner⟩ := s
  · have h := (claimExact d who fault).2.1
    simp only [h]
    split
    · exact ⟨rfl,rfl,rfl,Nat.le_refl _⟩
    · exact ⟨rfl,rfl,(migrationExact d).2.2.1,Nat.le_succ _⟩
  · rw [lockedExact]
    exact ⟨rfl,rfl,rfl,Nat.le_refl _⟩

inductive Controller where
  | acquire (who : Nat) (fault : ClaimExit)
  | release (who : Nat)

def control (s : Session) : Controller → Session
  | .acquire who fault => (claim s who fault).1
  | .release who => if s.owner == some who then ⟨s.disk,none⟩ else s

theorem handoffTrace (s : Session) (events : List Controller) :
    let t := events.foldl control s
    t.disk.queue = s.disk.queue ∧ t.disk.payload = s.disk.payload ∧
    t.disk.rows.map Stored.id = s.disk.rows.map Stored.id ∧
    t.disk.epoch ≥ s.disk.epoch := by
  induction events generalizing s with
  | nil => exact ⟨rfl,rfl,rfl,Nat.le_refl _⟩
  | cons event events ih =>
    have one :
        let t := control s event
        t.disk.queue = s.disk.queue ∧ t.disk.payload = s.disk.payload ∧
        t.disk.rows.map Stored.id = s.disk.rows.map Stored.id ∧
        t.disk.epoch ≥ s.disk.epoch := by
      cases event with
      | acquire who fault => exact claimKeeps s who fault
      | release who =>
        simp only [control]
        split <;> exact ⟨rfl,rfl,rfl,Nat.le_refl _⟩
    have rest := ih (control s event)
    exact ⟨rest.1.trans one.1,rest.2.1.trans one.2.1,rest.2.2.1.trans one.2.2.1,
      Nat.le_trans one.2.2.2 rest.2.2.2⟩

#print axioms forwardExact
#print axioms cleanDispatch
#print axioms invalidFrame
#print axioms resetExact
#print axioms migrationExact
#print axioms freshExact
#print axioms claimExact
#print axioms lockedExact
#print axioms handoffTrace

theorem linkExact (q : List Nat) (r : Stored) :
    linkError q r = false ↔
    (r.batch.isSome = true ↔ r.state = .settled ∨ r.state = .retired) ∧
      (r.id ∈ q → r.state = .settled ∧ r.batch = some r.id) ∧
      (r.state = .settled → ∃ n, r.batch = some n ∧ n ∈ q) := by
  obtain ⟨id,e,st,b⟩ := r
  cases st <;> cases b <;> simp [linkError] <;> grind

theorem bodyExact (d : Disk) (extra : Bool) (n : Nat) (v : Value) :
    body d extra n = some v ↔ (∀ r ∈ d.rows, linkError d.queue r = false) ∧
      (d.payload n = some v ∧ Everywhere v) ∧ listed v = selected d.rows n ∧ extra = true := by
  rw [← parsedExact]
  have allRows : (∀ r ∈ d.rows, linkError d.queue r = false) ↔
      d.rows.any (linkError d.queue) = false := by simp
  rw [allRows]
  cases h : d.rows.any (linkError d.queue) <;> cases hp : parse (d.payload n) <;>
    simp [body,h,hp]
  grind

def AllowedReason (v : Value) : Prop :=
  v = .null ∨ v = .text "verified_checkpoint" ∨ v = .text "abandoned_run"

theorem reasonAllowed (v : Value) : reasonOK v = true ↔ AllowedReason v := by
  cases v <;> simp [reasonOK,AllowedReason,Value.sameText,Value.isNull]

theorem archiveExact (m : Metadata) (v : Value) (n : Nat) :
    let r := v.field "retirement_reason"
    archiveOK m v n = true ↔ AllowedReason r ∧
      v.field "checkpoint_recovery" = .flag (r.sameText "verified_checkpoint") ∧
      (r = .null ∨ ∃ a, m.archive n = some a ∧ Everywhere a ∧ m.encode a = m.encode v) := by
  have nullEq (x : Value) : x.isNull = true ↔ x = .null := by cases x <;> simp [Value.isNull]
  have flagEq (x : Value) (b : Bool) : x.isFlag b = true ↔ x = .flag b := by
    cases x <;> simp [Value.isFlag]
  simp [archiveOK,reasonAllowed,flagEq,nullEq,Option.any,← and_assoc]
  cases h : parse (m.archive n) <;> simp [h,← parsedExact]

theorem rowPermitted (v r : Value) :
    permitted v r = true ↔
      (included v r = true → r.field "state" = .text "submitting" ∨ r.field "state" = .text "unknown") ∧
      (included v r = false → (key r).number = (key v).number) := by
  cases h : included v r <;> cases eq : r.field "state" <;> simp [permitted,h,eq,Value.sameText]

theorem rowProjection (v row : Value) :
    let retired := !(v.field "retirement_reason").isNull && (key row).number != (key v).number
    (projectRow v row).field "state" = .text (if retired then "retired" else "settled") ∧
    (projectRow v row).field "retirement_reason" =
      (if retired then v.field "retirement_reason" else .null) ∧
    (∀ k, k ≠ "state" → k ≠ "retirement_reason" → (projectRow v row).field k = row.field k) := by
  refine ⟨rfl,rfl,?_⟩
  intro k st why
  have strip (fs : List (String × Value)) :
      (fs.filter (fun p => p.1 != "state" && p.1 != "retirement_reason")).lookup k = fs.lookup k := by
    induction fs with
    | nil => rfl
    | cons p ps ih =>
      obtain ⟨name,value⟩ := p
      by_cases same : k = name
      · subst name; simp [st,why]
      · rw [List.filter_cons]
        split <;> simp [List.lookup,beq_eq_false_iff_ne.mpr same,ih]
  cases row <;> simp [projectRow,Value.field,List.lookup,beq_eq_false_iff_ne.mpr st,beq_eq_false_iff_ne.mpr why,strip]

theorem metadataExact (m : Metadata) (d : Disk) (n : Nat) (v : Value) :
    metaOK m d n v = true ↔ archiveOK m v n = true ∧
      (∀ row ∈ (v.field "requests").items, permitted v row = true) ∧
      (∀ row ∈ actualBatch m d n, AllowedReason (row.field "retirement_reason")) ∧
      m.encode (.array (expectedBatch v)) = m.encode (.array (actualBatch m d n)) := by
  simp only [metaOK,Bool.and_eq_true,List.all_eq_true,reasonAllowed,beq_iff_eq,and_assoc]

theorem checkedExact (m : Metadata) (d : Disk) (extra : Bool) (n : Nat) (v : Value) :
    checked m d extra n = some v ↔ (∀ r ∈ d.rows, linkError d.queue r = false) ∧
      (d.payload n = some v ∧ Everywhere v) ∧ listed v = selected d.rows n ∧
      extra = true ∧ metaOK m d n v = true := by
  simp only [checked,Option.filter_eq_some_iff,bodyExact,and_assoc]

open Runtime.Effects

-- SDK acceptance and dispatch are separate obligations. This boundary
-- requires a faithful projection of the message to this tool's arguments.
structure Request where
  line : Option Value
  who : Nat
  fault : ClaimExit
  sdk : Bool
  details : Metadata
  extra : Bool
  finish : EndAck

def argument (v : Value) := ((v.field "params").field "arguments").field "receipt_id"

def route (x : Request) (v : Value) : Bool :=
  x.sdk && (v.field "method").sameText "tools/call" &&
    ((v.field "params").field "name").sameText "ack_runtime_result" &&
    Keywords.validArgs Keywords.spec_ack_runtime_result ((v.field "params").field "arguments")

theorem ackEnvelope (x : Request) (v : Value) :
    route x v = true ↔ x.sdk = true ∧ v.field "method" = .text "tools/call" ∧
      (v.field "params").field "name" = .text "ack_runtime_result" ∧
      ∃ i, (v.field "params").field "arguments" = .object [("receipt_id",.integer i)] ∧
        1 ≤ i ∧ i ≤ 9223372036854775807 := by
  have text (a : Value) (s : String) : a.sameText s = true ↔ a = .text s := by
    cases a <;> simp [Value.sameText]
  simp [route,text,Keywords.ackArguments,and_assoc]

theorem originalId (x : Request) (v : Value) (n : Nat)
    (ok : route x v = true) (id : argument v = .integer n) :
    (v.field "params").field "arguments" = .object [("receipt_id",.integer n)] ∧
      1 ≤ (n : Int) ∧ (n : Int) ≤ 9223372036854775807 := by
  obtain ⟨_,_,_,i,eq,lo,hi⟩ := (ackEnvelope x v).mp ok
  unfold argument at id
  rw [eq] at id
  simp [Value.field] at id
  subst i
  exact ⟨eq,lo,hi⟩

def gate (x : Request) := (parse x.line).filter (route x)

def prepare (s : Session) (x : Request) : Session × Bool :=
  if (gate x).isSome then claim s x.who x.fault else (s,false)

def attempt (s : Session) (x : Request) : Call :=
  ⟨((gate x).map argument).getD .null, checked x.details (prepare s x).1.disk x.extra,
    if (prepare s x).2 then x.finish else .abort⟩

theorem prepareKeeps (s : Session) (x : Request) :
    let t := prepare s x
    t.1.disk.queue = s.disk.queue ∧ t.1.disk.payload = s.disk.payload ∧
    (t.2 = true → t.1.owner = some x.who ∧ (gate x).isSome = true) := by
  unfold prepare
  split
  · rename_i ok
    have keeps := claimKeeps s x.who x.fault
    refine ⟨keeps.1,keeps.2.1,fun yes => ⟨?_,ok⟩⟩
    obtain ⟨d,_|owner⟩ := s
    · simpa only [yes,ite_true] using (claimExact d x.who x.fault).2.2
    · simp [lockedExact] at yes ⊢
      exact yes
  · exact ⟨rfl,rfl,by simp⟩

theorem rejectedRetains (s : Session) (x : Request) (unique : s.disk.queue.Nodup)
    (no : (prepare s x).2 = false) (settled : Bool) (batch : Option Nat) :
    let result := perform s.disk.queue (attempt s x) settled batch
    result.remaining = s.disk.queue ∧ result.erased = (false,false) ∧ result.confirmed = false := by
  have denied : ¬ Authorized s.disk.queue (attempt s x) := by simp [Authorized,attempt,no]
  have h := ackFromValues _ (attempt s x) unique settled batch
  exact ⟨(h.2.2 denied).1,(h.2.2 denied).2,Bool.eq_false_iff.mpr fun ok => denied (h.1.mp ok).1⟩


def Evidence (s : Session) (x : Request) (n : Nat) (v : Value) : Prop :=
  s.disk.queue.head? = some n ∧ s.disk.payload n = some v ∧ Everywhere v ∧
  Receipt v n ∧ listed v = selected (prepare s x).1.disk.rows n ∧
  (prepare s x).1.owner = some x.who ∧ x.finish ≠ .abort ∧
  metaOK x.details (prepare s x).1.disk n v = true ∧
  ∃ frame, x.line = some frame ∧ Everywhere frame ∧ route x frame = true ∧
    argument frame = .integer n

theorem commitNeeds (s : Session) (x : Request)
    (auth : Authorized s.disk.queue (attempt s x)) : ∃ n v, Evidence s x n v := by
  obtain ⟨n,v,head,arg,readBody,valid,finish⟩ := auth
  have success : (prepare s x).2 = true := by
    by_cases no : (prepare s x).2 = true
    · exact no
    simp [attempt,no] at finish
  have kept := prepareKeeps s x
  obtain ⟨owner,admitted⟩ := kept.2.2 success
  obtain ⟨_,⟨payload,clean⟩,keys,_,details⟩ := (checkedExact x.details (prepare s x).1.disk x.extra n v).mp readBody
  rw [kept.2.1] at payload
  refine ⟨n,v,head,payload,clean,valid,keys,owner,by simpa [attempt,success] using finish,details,?_⟩
  cases eq : gate x with
  | none => simp [eq] at admitted
  | some frame =>
    have ok := Option.filter_eq_some_iff.mp eq
    have raw := (parsedExact ..).mp ok.1
    exact ⟨frame,raw.1,raw.2,ok.2,by simpa [attempt,eq] using arg⟩

-- Both directions matter: an implementation which always refuses
-- legitimate receipts must not be able to pass on safety alone.
def Eligible (s : Session) (x : Request) (n : Nat) (v : Value) : Prop :=
  Evidence s x n v ∧ (prepare s x).2 = true ∧ x.extra = true ∧
  ∀ r ∈ (prepare s x).1.disk.rows, linkError s.disk.queue r = false

theorem commitIff (s : Session) (x : Request) :
    Authorized s.disk.queue (attempt s x) ↔ ∃ n v, Eligible s x n v := by
  have kept := prepareKeeps s x
  constructor
  · intro auth
    obtain ⟨n,v,e⟩ := commitNeeds s x auth
    obtain ⟨k,u,_,_,readBody,_,finish⟩ := auth
    obtain ⟨links,_,_,extra,_⟩ := (checkedExact x.details (prepare s x).1.disk x.extra k u).mp readBody
    rw [kept.1] at links
    refine ⟨n,v,e,?_,extra,links⟩
    cases h : (prepare s x).2 with
    | true => rfl
    | false => simp [attempt,h] at finish
  · rintro ⟨n,v,e,acquired,extra,links⟩
    obtain ⟨head,payload,clean,valid,keys,_,finish,details,frame,line,safe,ok,arg⟩ := e
    have admitted : gate x = some frame :=
      Option.filter_eq_some_iff.mpr ⟨(parsedExact ..).mpr ⟨line,safe⟩,ok⟩
    refine ⟨n,v,head,by simp [attempt,admitted,arg],?_,valid,by simpa [attempt,acquired] using finish⟩
    apply (checkedExact ..).mpr
    rw [kept.1,kept.2.1]
    exact ⟨links,⟨payload,clean⟩,keys,extra,details⟩

theorem queueChangesIff (s : Session) (x : Request) (unique : s.disk.queue.Nodup) :
    let result := perform s.disk.queue (attempt s x) false none
    (result.remaining ≠ s.disk.queue ↔ ∃ n v, Eligible s x n v) ∧
      (result.confirmed = true ↔ (∃ n v, Eligible s x n v) ∧ x.finish = .returned) := by
  have step := ackFromValues _ (attempt s x) unique false none
  rw [← commitIff]
  by_cases auth : Authorized s.disk.queue (attempt s x)
  · obtain ⟨n,v,e,held,_⟩ := (commitIff s x).mp auth
    have shorter : s.disk.queue.tail ≠ s.disk.queue := by
      have head := e.1
      cases h : s.disk.queue with
      | nil => simp [h] at head
      | cons k ks =>
        intro equal
        have lengths := congrArg List.length equal
        simp at lengths
    exact ⟨iff_of_true (by rw [(step.2.1 auth).1]; exact shorter) auth,
      step.1.trans (by simp [attempt,held])⟩
  · exact ⟨iff_of_false (fun ne => ne (step.2.2 auth).1) auth,step.1.trans (by simp [auth])⟩

-- Both DELETEs refer to this same pinned batch. Inspect an arbitrary row,
-- including rows absent from the caller's declared list.
theorem noHiddenErase (s : Session) (x : Request) (unique : s.disk.queue.Nodup)
    (r : Stored) (stored : r ∈ (prepare s x).1.disk.rows) :
    let result := perform s.disk.queue (attempt s x) (r.state == .settled) r.batch
    result.erased.1 = true ∨ result.erased.2 = true →
      ∃ n v original, Evidence s x n v ∧ r.batch = some n ∧ r.state = .settled ∧
        original ∈ (v.field "requests").items ∧ included v original ∧ key original = .integer r.id := by
  intro result deleted
  have spec := ackFromValues _ (attempt s x) unique (r.state == .settled) r.batch
  by_cases auth : Authorized s.disk.queue (attempt s x)
  · obtain ⟨n,v,e⟩ := commitNeeds s x auth
    simp [result,(spec.2.1 auth).2,e.1] at deleted
    have mem : (r.id : Int) ∈ selected (prepare s x).1.disk.rows n :=
      List.mem_map.mpr ⟨r,List.mem_filter.mpr ⟨stored,by simp [deleted.2]⟩,rfl⟩
    rw [← e.2.2.2.2.1] at mem
    obtain ⟨orig,found,eq⟩ := List.mem_map.mp mem
    obtain ⟨member,inc⟩ := List.mem_filter.mp found
    refine ⟨n,v,orig,e,deleted.2,deleted.1,member,inc,?_⟩
    obtain ⟨_,_,_,_,_,_,_,keys,keyList,_⟩ := e.2.2.2.1
    have existsKey : key orig ∈ (v.field "requests").items.map key := List.mem_map.mpr ⟨_,member,rfl⟩
    rw [keyList] at existsKey
    obtain ⟨k,_,hk⟩ := List.mem_map.mp existsKey
    rw [← hk] at eq ⊢
    exact congrArg Value.integer eq
  · simp [result,(spec.2.2 auth).2] at deleted

theorem guardedBarrier (q : List Nat) (frames : List (Option Value)) (decode : Value → Invocation)
    (id : Nat) (unique : q.Nodup) (present : id ∈ q)
    (bad : ∀ v, some v ∈ frames → Everywhere v → (decode v).misses id)
    (next : Boundary) (write : next.contract.val.kind = .write) :
    Admission.observed next.contract.val
      (next.input (Effects.replay q (bindTrace q ((forward frames).map decode))).2) = .blocked true := by
  apply typedBarrier _ _ id unique present _ next write
  intro x mem
  obtain ⟨v,h,rfl⟩ := List.mem_map.mp mem
  exact bad v ((cleanDispatch ..).mp h).1 ((cleanDispatch ..).mp h).2

#print axioms linkExact
#print axioms bodyExact
#print axioms prepareKeeps
#print axioms rejectedRetains
#print axioms commitNeeds
#print axioms noHiddenErase
#print axioms guardedBarrier
end Runtime.Journal
