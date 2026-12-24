import Checkpoints

namespace Runtime.Skip
open Runtime.Data Runtime.Signals Runtime.Project Runtime.Admission Runtime.Business

def Verified (ns : List Nat) (steps : List Value) : Prop :=
  ValidRoster ns true true ∧ ns = ns.mergeSort ∧ steps.length ≤ ns.length ∧
    ∀ p ∈ ns.zip steps, p.2.isObject = true ∧ p.2.field "unit_id" = .integer p.1 ∧
      ChildEvidence p.1 (p.2.field "outcome")

theorem prefixChecked (ns : List Nat) (steps : List Value) :
    validPrefix ns steps = true ↔ Verified ns steps := by
  have limit (n : Nat) : n ≤ 4294967295 ↔ n < 2^32 := by omega
  simp [validPrefix,Verified,ValidRoster,limit,intFieldExact,skipCompletedExact]
  grind

def Owns (r : Slot) (id epoch : Nat) : Prop :=
  r.id = id ∧ r.epoch = epoch ∧ r.batch = true ∧ r.active = true

theorem eligibleExact (r : Slot) (id epoch : Nat) (first : Bool) (plan previous : String) :
    eligible r id epoch first plan previous = true ↔ Owns r id epoch ∧
      ((first = true ∧ r.state = "recorded" ∧ r.plan = none ∧ r.results = none) ∨
       (first = false ∧ r.state = "submitting" ∧ r.plan = some plan ∧ r.results = some previous)) := by
  cases first <;> simp [eligible,Owns,and_assoc]

theorem stepCommitted (r : Slot) (id epoch : Nat) (ns : List Nat) (steps : List Value)
    (roster : List Nat → String) (encode : List Value → String) (commit : Bool) :
    (persist r id epoch ns steps roster encode commit).2 = true ↔
      Verified ns steps ∧ Owns r id epoch ∧ commit = true ∧
      ((steps = [] ∧ r.state = "recorded" ∧ r.plan = none ∧ r.results = none) ∨
       (steps ≠ [] ∧ r.state = "submitting" ∧ r.plan = some (roster ns) ∧
        r.results = some (encode steps.dropLast))) := by
  unfold persist
  split <;> simp [prefixChecked,eligibleExact] at * <;> grind

theorem checkpointAtomic (r : Slot) (id epoch : Nat) (ns : List Nat) (steps : List Value)
    (roster : List Nat → String) (encode : List Value → String) (commit : Bool) :
    let result := persist r id epoch ns steps roster encode commit
    if result.2 then result.1 = {r with plan := some (roster ns), results := some (encode steps)}
    else result.1 = r := by
  simp only [persist]
  split
  · rename_i h
    simp only [Bool.and_eq_true,eligibleExact] at h
    rcases h.1.2.2 with h|h
    · simp [h.1]
    · simp [h.1,h.2.2.1]
  · rfl

def SafeTrace (reply : Nat → Signals.Reply) (ns : List Nat) (t : Trace) : Prop :=
  t.called <+: ns ∧ t.durable <+: t.called ∧ t.called.length ≤ t.durable.length + 1 ∧
    (∀ i ∈ t.durable, Done i (reply i)) ∧ (t.confirmed = true → t.durable = ns)

theorem cutSafe (reply : Nat → Signals.Reply) (cut : Nat → Cut) (ns : List Nat) :
    SafeTrace reply ns (trace reply cut ns) := by
  induction ns with
  | nil => simp [SafeTrace,trace]
  | cons n ns ih =>
    rw [trace]
    split
    · simp [SafeTrace]
    split
    · simp [SafeTrace]
    rename_i h
    have good : Done n (reply n) := by
      simp [proceedExact] at h
      exact h.1.2
    split
    · simp [SafeTrace,good]
    obtain ⟨⟨xs,hx⟩,⟨ys,hy⟩,size,done,full⟩ := ih
    exact ⟨⟨xs,congrArg (List.cons n) hx⟩,⟨ys,congrArg (List.cons n) hy⟩,
      Nat.succ_le_succ size,by simp [good]; exact done,fun ok => congrArg (List.cons n) (full ok)⟩

theorem rollbackStops (reply : Nat → Signals.Reply) (cut : Nat → Cut)
    (n : Nat) (ns : List Nat) (fault : cut n = .rollback) :
    let t := trace reply cut (n :: ns)
    t.called = [n] ∧ t.durable = [] ∧ t.confirmed = false := by
  simp [trace,fault]

theorem normalTrace (reply : Nat → Signals.Reply) (ns : List Nat) :
    let t := trace reply (fun _ => .normal) ns
    let p := runSkips reply ns
    t.called = p.called ∧ t.durable = p.done ∧ (t.confirmed = true ↔ p.stopped = none) := by
  induction ns with
  | nil => simp [trace,runSkips]
  | cons n ns ih =>
    cases h : proceed n (reply n) <;> simp [trace,runSkips,h] at * <;> exact ih

-- A live owner of a child cannot take ownership of the parent's remaining tail.
theorem batchVisible (rows : List (Nat × Row)) (q : List Nat) (id : Nat) (r : Row)
    (present : (id,r) ∈ rows) (batch : r.batch = true) :
    id ∈ (Effects.status true false q.head? rows).keys := by
  apply ((Effects.journalStatusExact rows q).2.1 id).mpr
  exact ⟨(id,r),present,rfl,.inr (by simp [Row.owned,batch])⟩

theorem batchBlocks (rs : List Row) (r : Row) (present : r ∈ rs) (pending : r.batch = true)
    (x : AtBoundary) (orphan : x.orphan = rs.any Row.orphan)
    (c : Contract) (hc : c ∈ entries) (write : c.kind = .write) :
    Admission.observed c x = .blocked true ∧ expected c x = .blocked true := by
  have guard : rs.any Row.orphan = true :=
    List.any_eq_true.mpr ⟨r,present,by simp [Row.orphan,pythonOrphan,pending]⟩
  have batch := List.all_eq_true.mp batchClass c hc
  simp [write] at batch
  obtain ⟨ro, io, _⟩ := ordinaryWrite c hc write
  rw [← decisionExact c hc]
  simp [Admission.observed, write, batch, ro, io, orphan, show (Kind.write == Kind.recovery) = false from rfl, guard,pythonReject]

open Runtime.Journal
theorem envelopeExact (v row : Value) :
    let o := v.field "outcome"
    envelope v row = true ↔ row.field "tool" = .text "skip_remaining_units" ∧
      v.field "tool" = .text "skip_remaining_units" ∧ (key row).number = (key v).number ∧
      (row.field "skip_progress").isObject = true ∧ o.isObject = true ∧
      o.field "version" = .integer 1 ∧ o.field "kind" = .text "action" ∧
      o.has "code" = true ∧ o.field "code" = .null := by
  have null (x : Value) : x.isNull = true ↔ x = .null := by
    cases x <;> simp [Value.isNull]
  simp [envelope,textFieldExact,intFieldExact,null,and_assoc]


def PrefixMatch (json sortedJSON : Value → String) (row p d : Value) : Prop :=
  let n := (resultsOf p).length
  d.isObject = true ∧ d.field "action" = .text "skip_remaining_units" ∧
  json (d.field "completed_units") = json (idsOf p) ∧
  json (p.field "completed_units") = json (idsOf p) ∧
  (d.field "results").isArray = true ∧
  sortedJSON (.array ((resultsOf d).take n)) = sortedJSON (.array (resultsOf p)) ∧
  (row.field "state" = .text "recorded" → rosterOf p = [])

theorem alignedExact (json sortedJSON : Value → String) (row p d : Value) :
    aligned json sortedJSON row p d = true ↔ PrefixMatch json sortedJSON row p d := by
  simp [aligned,PrefixMatch,textFieldExact,and_assoc]
  grind [textFieldExact]

def EndEvidence (ns : List Nat) (n : Nat) (o : Value) : Prop :=
  let d := o.field "data"
  let actual := resultsOf d
  (n = ns.length ∧ o.field "status" = .text "confirmed" ∧
   d.has "stopped_unit" = false ∧ actual.length = n) ∨
  (n < ns.length ∧ o.field "status" = .text "stopped" ∧ actual.length = n + 1 ∧
   ∃ next last, ns[n]? = some next ∧ actual[n]? = some last ∧
    d.field "stopped_unit" = .integer next ∧ last.isObject = true ∧
    last.field "unit_id" = .integer next ∧ (last.field "outcome").isObject = true ∧
    (last.field "outcome").field "status" = .text "not_submitted" ∧
    ¬ ChildEvidence next (last.field "outcome"))

theorem endingExact (ns : List Nat) (n : Nat) (o : Value) (le : n ≤ ns.length) :
    ending ns n o = true ↔ EndEvidence ns n o := by
  have intEq (v : Value) (i : Nat) :
      (v.isInt = true ∧ v.number = (i : Int)) ↔ v = .integer i := by
    cases v <;> simp [Value.isInt,Value.number]
  by_cases eq : n = ns.length
  · simp [ending,EndEvidence,eq,textFieldExact,and_assoc]
  have lt : n < ns.length := by omega
  have hn := List.getElem?_eq_getElem lt
  let actual := resultsOf (o.field "data")
  by_cases len : actual.length = n + 1
  · have hl := List.getElem?_eq_getElem (show n < actual.length by omega)
    simp [ending,EndEvidence,eq,lt,show resultsOf (o.field "data") = actual from rfl,
      len,textFieldExact,← Bool.not_eq_true,skipCompletedExact]
    grind
  · simp [ending,EndEvidence,eq,lt,show resultsOf (o.field "data") = actual from rfl,len]

def Signed (json sortedJSON : Value → String) (v row : Value) : Prop :=
  let p := row.field "skip_progress"
  let o := v.field "outcome"
  envelope v row = true ∧ typedPlan p = true ∧ Verified (rosterOf p) (resultsOf p) ∧
  PrefixMatch json sortedJSON row p (o.field "data") ∧
  EndEvidence (rosterOf p) (resultsOf p).length o

theorem signedExact (json sortedJSON : Value → String) (v row : Value)
    (present : row.has "skip_progress" = true) :
    allowRow json sortedJSON v row = true ↔ Signed json sortedJSON v row := by
  simp [allowRow,Signed,present,prefixChecked,alignedExact,and_assoc]
  by_cases h : Verified (rosterOf (row.field "skip_progress")) (resultsOf (row.field "skip_progress"))
  · simp [endingExact _ _ _ h.2.2.1]
  · simp [h]

-- Instantiate the previously opaque validation bit at the actual queue head.
-- Other validation failures still reject. No caller can override a bad batch.
def screen (json sortedJSON : Value → String) (s : Session) (x : Request) : Request :=
  { x with extra := x.extra &&
    (s.disk.queue.head?.bind s.disk.payload).any (deliverable json sortedJSON) }

theorem rejectedBatchRetains (json sortedJSON : Value → String) (s : Session) (x : Request)
    (unique : s.disk.queue.Nodup) (id : Nat) (v row : Value)
    (head : s.disk.queue.head? = some id) (body : s.disk.payload id = some v)
    (ordinary : v.field "retirement_reason" = .null)
    (member : row ∈ (v.field "requests").items) (present : row.has "skip_progress" = true)
    (bad : ¬ Signed json sortedJSON v row) :
    let a := attempt s (screen json sortedJSON s x)
    let result := perform s.disk.queue a false none
    result.remaining = s.disk.queue ∧ result.confirmed = false := by
  have denied : deliverable json sortedJSON v = false := by
    apply Bool.eq_false_iff.mpr
    simp [deliverable,ordinary,Value.isNull]
    exact ⟨row,member,Bool.eq_false_iff.mpr (fun h => bad ((signedExact _ _ _ _ present).mp h))⟩
  have extra : (screen json sortedJSON s x).extra = false := by
    simp [screen,head,body,denied]
  have nope : ¬ ∃ k u, Eligible s (screen json sortedJSON s x) k u := by
    rintro ⟨_,_,_,_,ok,_⟩
    simp [extra] at ok
  have q := queueChangesIff s (screen json sortedJSON s x) unique
  exact ⟨Classical.byContradiction fun ne => nope (q.1.mp ne),Bool.eq_false_iff.mpr fun yes => nope (q.2.mp yes).1⟩

end Runtime.Skip
