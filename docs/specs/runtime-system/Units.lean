import Signals

namespace Runtime.Signals
open Runtime.Lang Runtime.Business

def ReturnsBool (raw : Returns) (v : Bool) := ∃ rest, raw = some (.flag v :: rest)

theorem idleExact (raw : Returns) :
    (coreText raw = "false" ↔ ReturnsBool raw false) ∧
    ("busy:" ++ coreText raw = "busy:false" ↔ ReturnsBool raw false) ∧
    (coreText raw = "true" ↔ ReturnsBool raw true) := by
  unfold ReturnsBool coreText
  rw [← protectedReturns,← protectedReturns]
  cases readBoolean raw with
  | flag b => cases b <;> decide
  | _ => simp [asBool]

theorem notReadyExact (raw : Returns) :
    readyText raw = "ready:false" ↔ ReturnsBool raw false := by
  unfold ReturnsBool readyText
  rw [← protectedReturns]
  cases readBoolean raw with
  | flag b => cases b <;> decide
  | _ => simp [asBool]

def Activity (k : Kind) (a : Activities) (label : String) : Prop :=
  ∃ num, a.observed = some num ∧
    (((k = .skip ∧ a.hold = some num) ∨ (k = .fortify ∧ a.sleep = some num)) ∨
      (a.started = true ∧ (a.operation = some num ∨ a.hold = some num ∨
        (label = "FORTIFIED" ∧ a.sentry = some num))))

theorem activityExact (k : Kind) (a : Activities) (label : String) :
    matched k a label = true ↔ Activity k a label := by
  cases k <;> cases h : a.observed <;> simp [matched,Activity,h]

def Identified (r : Binding) (token owner : String) (n : Nat) : Prop :=
  r.rows = 1 ∧ r.width = n ∧ r.token = token ∧ r.owner = owner ∧
    r.canonical = true ∧ r.id < 2^32 ∧
    ((r.requested < 65536 ∧ r.id % 65536 = r.requested) ∨
     (r.requested ≥ 65536 ∧ r.id = r.requested))

theorem boundUnit (r : Binding) (token owner : String) (n : Nat) :
    bound r token owner n = true ↔ Identified r token owner n := by
  simp only [bound,Identified, Bool.and_eq_true, beq_iff_eq,unitExact,and_assoc]

theorem readinessExact (k : Kind) (a : Activities) (r : Binding) (token owner : String)
    (ready busy : Returns) (label : String) :
    readiness k a r token owner ready busy label = true ↔
      Activity k a label ∧ Identified r token owner 7 ∧ ReturnsBool ready false ∧
      ReturnsBool busy false ∧
      ((k = .skip ∧ label = "SKIPPED") ∨
        (k = .fortify ∧ (label = "FORTIFIED" ∨ label = "SLEEPING"))) := by
  cases k <;> simp [readiness,activityExact,boundUnit,notReadyExact,(idleExact busy).2.1,and_assoc]

-- Lua supplies nil on zero returns at a fixed-width assignment. A failed
-- pcall, including one with a nil error object, has a false success bit.
theorem destinationExact (raw : Returns) :
    cleared raw = true ↔ raw = some [] ∨ ∃ rest, raw = some (.absent :: rest) := by
  cases raw with
  | none => simp [cleared]
  | some xs => cases xs <;> simp [cleared]

theorem cancelExact (r : Binding) (token owner : String) (busy queue : Returns)
    (digits : Bool) (origin now : String) :
    cancelled r token owner busy queue digits origin now = true ↔
      Identified r token owner 9 ∧ digits = true ∧ now = origin ∧
      (queue = some [] ∨ ∃ rest, queue = some (.absent :: rest)) ∧ ReturnsBool busy false := by
  simp only [cancelled,Bool.and_eq_true,beq_iff_eq,boundUnit,destinationExact,(idleExact busy).1,and_assoc]

theorem scoutCancelExact (lines : List Line) (token unitId x y : String)
    (exploring pending : Option Bool) :
    scoutCancelled lines token unitId x y exploring pending = true ↔
      (∀ l ∈ lines, l.forbidden = false) ∧
      (lines.filter Line.selected).map Line.fields = [["SCOUT_CANCEL_OBSERVED", token, unitId, x, y]] ∧
      exploring = some false ∧ pending = some false := by
  simp [scoutCancelled,oneExact,and_assoc]

#print axioms scoutCancelExact
#print axioms idleExact
#print axioms notReadyExact
#print axioms activityExact
#print axioms boundUnit
#print axioms readinessExact
#print axioms destinationExact
#print axioms cancelExact

def ValidRoster (ids : List Nat) (lexical footer : Bool) : Prop :=
  lexical = true ∧ (∀ n ∈ ids, n < 2^32) ∧ (ids.map (· % 65536)).Nodup ∧ footer = true

theorem rosterExact (ids : List Nat) (lexical footer : Bool) :
    rosterOK ids lexical footer = true ↔ ValidRoster ids lexical footer := by
  simp [rosterOK,ValidRoster,and_assoc]
  grind

theorem pinnedExact (me owner requested actual : Nat) :
    pinned me owner requested actual = true ↔ owner = me ∧ actual = requested := by
  simp [pinned]

open Runtime.Data

def ChildEvidence (n : Nat) (v : Value) : Prop :=
  let d := v.field "data"
  v.isObject = true ∧ v.field "version" = .integer 1 ∧ v.field "kind" = .text "action" ∧
  v.has "code" = true ∧ v.field "code" = .null ∧ d.isObject = true ∧
  d.field "action" = .text "skip" ∧ d.field "entity" = .array [.text "unit", .integer n] ∧
  ((v.field "status" = .text "confirmed" ∧ d.field "submitted" = .flag true ∧
    (d.has "noop" = false ∨ d.field "noop" = .flag false) ∧
    ∃ tok, d.field "request_id" = .text tok ∧ hex32 tok = true) ∨
   (v.field "status" = .text "not_submitted" ∧ d.field "noop" = .flag true ∧
    (d.has "submitted" = false ∨ d.field "submitted" = .flag false)))

theorem intFieldExact (v : Value) (n : Nat) :
    intField v n = true ↔ v = .integer n := by
  cases v <;> simp [intField,Value.isInt,Value.number]

theorem textFieldExact (v : Value) (s : String) :
    v.sameText s = true ↔ v = .text s := by
  cases v <;> simp [Value.sameText]

theorem rightUnitExact (v : Value) (n : Nat) :
    rightUnit v n = true ↔ v = .array [.text "unit", .integer n] := by
  cases v <;> try simp [rightUnit]
  rename_i xs
  rcases xs with _|⟨k,_|⟨i,_|tail⟩⟩ <;> simp [textFieldExact,intFieldExact]

theorem skipCompletedExact (n : Nat) (v : Value) :
    skipCompleted n v = true ↔ ChildEvidence n v := by
  have nullExact (x : Value) : x.isNull = true ↔ x = .null := by
    cases x <;> simp [Value.isNull]
  have tokenExact (x : Value) :
      (stringKey x).any hex32 = true ↔ ∃ tok, x = .text tok ∧ hex32 tok = true := by
    cases x <;> simp [stringKey]
  simp [skipCompleted,ChildEvidence,defaultFalse,rightUnitExact,intFieldExact,
    textFieldExact,nullExact,tokenExact,isFlagExact]
  split <;> rename_i h <;> rw [textFieldExact] at h <;> grind

def Done (n : Nat) (x : Reply) : Prop :=
  x.pending = false ∧ ChildEvidence n x.outcome

theorem proceedExact (n : Nat) (x : Reply) : proceed n x = true ↔ Done n x := by
  simp [proceed,Done,skipCompletedExact]

theorem skipComplete (reply : Nat → Reply) (ns : List Nat) :
    (runSkips reply ns).stopped = none ↔ ∀ n ∈ ns, Done n (reply n) := by
  induction ns with
  | nil => simp [runSkips]
  | cons n ns ih =>
    by_cases good : proceed n (reply n) = true
    · simp [runSkips,good,ih,(proceedExact _ _).mp good]
    · simp [runSkips,Bool.eq_false_iff.mpr good,← proceedExact]

theorem skipPrefix (reply : Nat → Reply) (ns : List Nat) :
    let out := runSkips reply ns
    out.called = out.done ++ out.stopped.toList ∧ out.called <+: ns ∧
    (∀ n ∈ out.done, Done n (reply n)) ∧
    (∀ n, out.stopped = some n → ¬ Done n (reply n)) := by
  induction ns with
  | nil => simp [runSkips]
  | cons n ns ih =>
    by_cases h : proceed n (reply n) = true
    · obtain ⟨calls,sub,success,stop⟩ := ih
      simp only [runSkips,h,Bool.not_true,Bool.false_eq_true,ite_false]
      obtain ⟨rest,eq⟩ := sub
      exact ⟨congrArg (List.cons n) calls,⟨rest,congrArg (List.cons n) eq⟩,
        by simp [(proceedExact _ _).mp h]; exact success,stop⟩
    · simp [runSkips,Bool.eq_false_iff.mpr h,← proceedExact]

theorem skipSafe (ids : List Nat) (lexical footer : Bool) (reply : Nat → Reply)
    (id me owner actual : Nat) (called : id ∈ skipCalls ids lexical footer reply)
    (admit : pinned me owner id actual = true) :
    ValidRoster ids lexical footer ∧ actual ∈ ids ∧ actual < 2^32 ∧ owner = me ∧
    ((skipCalls ids lexical footer reply).map (· % 65536)).Nodup := by
  obtain ⟨rfl,rfl⟩ := (pinnedExact ..).mp admit
  unfold skipCalls at *
  split at called
  · rename_i valid
    have ok := (rosterExact ..).mp valid
    have sub := (skipPrefix reply ids.mergeSort).2.1.sublist
    have perm : ids.mergeSort.Perm ids := List.mergeSort_perm ids _
    have mem := perm.mem_iff.mp (sub.subset called)
    simp only [valid,ite_true]
    exact ⟨ok,mem,ok.2.1 _ mem,trivial,((perm.map (· % 65536)).nodup_iff.mpr ok.2.2.1).sublist (sub.map _)⟩
  · simp at called

#print axioms rosterExact
#print axioms pinnedExact
#print axioms proceedExact
#print axioms skipComplete
#print axioms skipPrefix
#print axioms skipSafe

-- A prefix alone is insufficient: the implementation must never report a
-- successful batch after silently skipping the tail of the roster.
theorem skipAll (reply : Nat → Reply) (ns : List Nat) :
    (runSkips reply ns).stopped = none →
      (runSkips reply ns).called = ns ∧ (runSkips reply ns).done = ns := by
  induction ns with
  | nil => exact fun _ => ⟨rfl,rfl⟩
  | cons n ns ih =>
    intro success
    have allDone := (skipComplete reply _).mp success
    have first := (proceedExact _ _).mpr (allDone n (by simp))
    have rest := ih ((skipComplete reply ns).mpr fun i h => allDone i (by simp [h]))
    simp [runSkips,first,rest.1,rest.2]

-- Ordered coverage uses the input order selected by Python's sorted().
-- A stop can be localized at one exact index, before every remaining id.
theorem skipPartition (reply : Nat → Reply) (ids : List Nat) :
    let ns := ids.mergeSort
    let p := runSkips reply ns
    (∀ n ∈ p.done, Done n (reply n)) ∧
    ((p.stopped = none ∧ p.called = ns ∧ p.done = ns) ∨
      ∃ n tail, p.stopped = some n ∧ ¬ Done n (reply n) ∧
        p.called = p.done ++ [n] ∧ ns = p.called ++ tail) := by
  intro ns p
  obtain ⟨calls,pref,completed,bad⟩ := skipPrefix reply ns
  refine ⟨completed,?_⟩
  cases h : p.stopped with
  | none => exact .inl ⟨rfl,skipAll reply ns h⟩
  | some n =>
    obtain ⟨tail,eq⟩ := pref
    exact .inr ⟨n,tail,rfl,bad n h,by rw [show (runSkips reply ns).stopped = some n from h] at calls; exact calls,eq.symm⟩

#print axioms skipAll
#print axioms skipPartition
end Runtime.Signals
