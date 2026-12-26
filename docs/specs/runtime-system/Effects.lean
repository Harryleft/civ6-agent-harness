import Control

namespace Runtime.Effects
open Runtime.Business Runtime.Transport Runtime.Project

-- Cancellation can run before or after any await. The "sent" bit is
-- relative to the saved counter, not to completion of writer.drain.
theorem cancellationExact (continued external entered audited failed counted sent : Bool) :
    cancelDiscard continued external entered audited failed counted sent = true ↔
      continued = false ∧ external = false ∧
        ((entered = false ∧ (audited = true ∨ failed = true)) ∨
         (counted = true ∧ sent = false)) := by
  simp [cancelDiscard, zero]

theorem attemptedRetained (continued external audited failed counted : Bool) :
    cancelDiscard continued external true audited failed counted true = false := by
  simp [cancelDiscard, zero]

def protectedState (s : Tracker) : Prop :=
  s.external = true ∨ s.continued = true ∨ (s.entered = true ∧ s.sent = true)

theorem retainTrace (s : Tracker) (events : List Event) (h : protectedState s)
    (audited counted : Bool) :
    let t := events.foldl update s
    cancelDiscard t.continued t.external t.entered audited t.failed counted t.sent = false := by
  induction events generalizing s with
  | nil =>
    simp only [List.foldl_nil]
    apply Bool.eq_false_iff.mpr
    intro yes
    have := (cancellationExact ..).mp yes
    unfold protectedState at h
    grind
  | cons e es ih =>
    apply ih (update s e)
    cases e <;> simp [protectedState, update] at * <;> grind

theorem caughtThenSent (s : Tracker) (events : List Event) (counted : Bool) :
    let t := events.foldl update (update (update s .auditFailure) .opaqueSend)
    cancelDiscard t.continued t.external t.entered false t.failed counted t.sent = false :=
  retainTrace _ events (by simp [protectedState,update]) false counted

-- The delivery table is ordered by primary key. A successful DELETE removes
-- exactly the current row. Later rows need separate signatures.
def ackQueue (q : List Nat) (a : Attempt) : List Nat :=
  match q with
  | [] => []
  | n :: ns =>
    if (endpoint (some n) a false none).delivery.isSome then n :: ns else ns

theorem queueExact (q : List Nat) (a : Attempt) :
    ackQueue q a = if a.durable && q.head? == some a.id then q.tail else q := by
  cases q with
  | nil => simp [ackQueue]
  | cons n ns =>
    simp only [ackQueue, transactionExact, List.head?_cons, List.tail_cons]
    split <;> simp_all

def consume : List Nat → List Attempt → List Nat
  | q, [] => q
  | q, a :: more => consume (ackQueue q a) more

theorem queueSuffix (q : List Nat) (xs : List Attempt) :
    ∃ removed, q = removed ++ consume q xs ∧
      removed.Sublist ((xs.filter Attempt.durable).map Attempt.id) := by
  induction xs generalizing q with
  | nil => exact ⟨[], rfl, .slnil⟩
  | cons a xs ih =>
    rw [consume,queueExact]
    cases h : a.durable with
    | false =>
      obtain ⟨removed, eq, sub⟩ := ih q
      exact ⟨removed, by simpa, by simpa [h]⟩
    | true =>
      cases q with
      | nil =>
        obtain ⟨removed, eq, sub⟩ := ih []
        exact ⟨removed, by simpa using eq, by simpa [h] using sub.cons a.id⟩
      | cons n ns =>
        by_cases eq : n = a.id
        · subst n
          obtain ⟨removed, he, sub⟩ := ih ns
          exact ⟨a.id :: removed, by simpa, by simpa [h] using sub.cons_cons a.id⟩
        · obtain ⟨removed, he, sub⟩ := ih (n :: ns)
          exact ⟨removed, by simpa [eq], by simpa [h] using sub.cons a.id⟩

theorem queueBarrier (q : List Nat) (xs : List Attempt) (orphan recovery : Bool)
    (miss : ¬ q.Sublist ((xs.filter Attempt.durable).map Attempt.id)) :
    pythonReject false (consume q xs).head?.isSome orphan recovery = true := by
  obtain ⟨removed, eq, sub⟩ := queueSuffix q xs
  cases h : consume q xs with
  | nil =>
    rw [h,List.append_nil] at eq
    exact False.elim (miss (eq.symm ▸ sub))
  | cons => rfl

-- The status response projects both lists from the same snapshot. Owner
-- metadata and the suggested command are separate from this projection.
def Recovery.keys : Recovery → List Nat
  | .settled _ ids | .pending ids => ids
  | _ => []
def Recovery.receipt : Recovery → Option Nat
  | .settled n _ => some n
  | _ => none

theorem journalStatusExact (rows : List (Nat × Row)) (q : List Nat) :
    let r := status true false q.head? rows
    r.receipt = q.head? ∧
    (∀ i, i ∈ r.keys ↔ ∃ x ∈ rows, x.1 = i ∧ (x.2.old = true ∨ x.2.owned = false)) ∧
    status true true q.head? rows = .unavailable := by
  have fields : ∀ x : Nat × Row, x.2.orphan = true ↔ x.2.old = true ∨ x.2.owned = false := by
    rintro ⟨_,s,old,live,batch⟩
    cases s <;> cases old <;> cases live <;> cases batch <;> exact of_decide_eq_true rfl
  let keys := (rows.filter (fun x => x.2.orphan)).map Prod.fst
  have project : (status true false q.head? rows).keys = keys := by
    cases q with
    | cons => rfl
    | nil =>
      change (if keys.isEmpty then Recovery.clear else .pending keys).keys = keys
      cases keys <;> rfl
  have receipt : (status true false q.head? rows).receipt = q.head? := by
    cases q with
    | cons => rfl
    | nil =>
      change (if keys.isEmpty then Recovery.clear else .pending keys).receipt = none
      split <;> rfl
  refine ⟨receipt, fun i => ?_, rfl⟩
  rw [project]
  simp [keys,fields]
  grind

def replaces (tool : String) : Prop :=
  tool = "load_save" ∨ tool = "load_game_save" ∨ tool = "reload_game_save" ∨
  tool = "kill_game" ∨ tool = "return_to_main_menu" ∨ tool = "launch_game" ∨
  tool = "load_save_from_menu" ∨ tool = "restart_and_load" ∨ tool = "restart_run"

-- Reviewed separately from the action set extracted into Control.lean.
def recoverableUnitActions : List String :=
  ["attack", "bury_treasure", "capture_boat", "careening", "crippled_gdr_melee",
   "dread_pirate_active", "hoarder_active", "holy_fervor", "immortal_melee",
   "minister", "move", "pacify", "place_trap", "privateer_active", "purge",
   "sacrifice_to_gdr", "shore_party", "shore_party_embark", "study",
   "swashbuckler_active", "unit_cloak", "unit_rad_spread", "unit_shield", "visit_tavern"]

def eligible (c : Candidate) : Prop :=
  c.row.old = true ∧
  (c.tool = "purchase_tile" ∨ c.tool = "purchase_item" ∨ c.tool = "end_turn" ∨
    c.tool = "city_attack" ∨ (c.tool = "unit_action" ∧ c.action ∈ recoverableUnitActions)) ∧
  c.object = true ∧ c.conflict = false ∧ c.interrupted = false ∧ c.token = true ∧ c.same = true

theorem availableExact (p : List Bool) (xs : List Candidate) :
    available p xs = true ↔ true ∉ p ∧ ∀ x ∈ xs, ¬ replaces x.tool := by
  have exactList (t : String) : t ∈ replacements ↔ replaces t := by
    simp [replacements,replaces]
    grind
  simp [available,exactList]

theorem candidateExact (c : Candidate) :
    (c.row.orphan = true ∧ candidate c = true) ↔ eligible c := by
  have orphan : c.row.old = true → c.row.orphan = true := by
    intro h
    simp [Row.orphan,pythonOrphan,h]
  have reviewed : unitEffectIntents = recoverableUnitActions := by rfl
  simp [candidate,eligible,Candidate.witness,probeGuardExact,reviewed]
  grind

-- No successful advice can skip an earlier eligible row. Replacement
-- records block even when they were filtered out as locally owned.
theorem firstProbe (p : List Bool) (q : Option Nat) (xs : List Candidate) (c : Candidate) :
    suggest p q xs = some c ↔ q = none ∧ true ∉ p ∧
      (∀ x ∈ xs, ¬ replaces x.tool) ∧ eligible c ∧
      ∃ pre post, xs = pre ++ c :: post ∧ ∀ x ∈ pre, ¬ eligible x := by
  have denied (x : Candidate) : (x.row.orphan = false ∨ candidate x = false) ↔ ¬ eligible x := by
    rw [← candidateExact]
    cases x.row.orphan <;> cases candidate x <;> simp
  simp [suggest,denied,List.find?_filter,List.find?_eq_some_iff_append,
    candidateExact,availableExact,and_assoc]

-- A stable snapshot with unique primary keys, an unchanged owner and
-- a successful lease permits entering the probe. Evidence can still fail.
theorem adviceAdmitted (p : List Bool) (q : Option Nat) (xs : List Candidate) (c : Candidate)
    (keys : ∀ x ∈ xs, ∀ y ∈ xs, x.key = y.key → x = y)
    (advice : suggest p q xs = some c) : probeStart c.key p q xs = true := by
  obtain ⟨rfl,free,safe,h,pre,post,eq,_⟩ := (firstProbe p q xs c).mp advice
  have mem : c ∈ xs := by rw [eq]; simp
  have openGate := (availableExact p xs).mpr ⟨free,safe⟩
  have valid := (candidateExact c).mpr h
  have good : c.witness = true := (Bool.and_eq_true _ _ |>.mp valid.2).2
  unfold probeStart
  cases found : xs.find? (·.key == c.key) with
  | none => exact False.elim (List.find?_eq_none.mp found c mem (by simp))
  | some x =>
    have same := keys x (List.mem_of_find?_eq_some found) c mem (by simpa using List.find?_some found)
    simp [same,openGate,h.1,good]

theorem readAfterAck (rows : List (Nat × Row)) (q : List Nat) (xs : List Attempt) :
    (status true false (consume q xs).head? rows).receipt = (consume q xs).head? ∧
    ((status true false (consume q xs).head? rows).receipt = none →
      q.Sublist ((xs.filter Attempt.durable).map Attempt.id)) := by
  have h := (journalStatusExact rows (consume q xs)).1
  refine ⟨h, fun no => ?_⟩
  obtain ⟨removed, eq, sub⟩ := queueSuffix q xs
  rw [h] at no
  simp at no
  rw [no,List.append_nil] at eq
  exact eq.symm ▸ sub

theorem flaggedRead (good pending recovery error : Bool) :
    unresolved good pending recovery error = false ↔
      good = true ∧ pending = false ∧ recovery = false ∧ error = false := by
  simp [unresolved, and_assoc]

def proceed (x : Child) : Prop :=
  x.cancelled = false ∧ x.raised = false ∧ permitsNext x.facts

theorem batchPrefix (before after : List Child) (ok : ∀ x ∈ before, proceed x)
    (acc : List (String × String × Bool)) :
    let tail := batch (acc ++ before.map Child.record) after
    batch acc (before ++ after) =
      { tail with calls := before.map Child.command ++ tail.calls } := by
  induction before generalizing acc with
  | nil => simp
  | cons x xs ih =>
    obtain ⟨cancel,except,h⟩ := ok x (by simp)
    have no : (x.reply.structured && x.receipt.isSome) = false := by
      unfold permitsNext Child.facts at h
      simp at h
      split at h <;> grind
    have rest := ih (fun y hy => ok y (by simp [hy])) (acc ++ [x.record])
    simp [batch, cancel, except, no, (continueExact x.facts).mpr h, rest, List.append_assoc]

theorem batchStop (before after : List Child) (x : Child)
    (ok : ∀ y ∈ before, proceed y) (stop : ¬ proceed x) :
    let out := batch [] (before ++ x :: after)
    out.calls = (before ++ [x]).map Child.command ∧
    out.records = (before.map Child.record ++ if x.cancelled then [] else [x.record]) ∧
    out.finish = (if x.cancelled then .cancelled else if x.raised then .error else
      if x.reply.structured && x.receipt.isSome then .delivered (x.receipt.getD 0) else .stopped) := by
  have h := batchPrefix before (x :: after) ok []
  simp only [h]
  unfold proceed at stop
  cases c : x.cancelled <;> cases e : x.raised <;>
    simp [batch,c,e] at * <;> split <;> simp_all
  have no : go x.facts = false := Bool.eq_false_iff.mpr (fun h => stop ((continueExact _).mp h))
  simp [no]

theorem batchComplete (xs : List Child) (ok : ∀ x ∈ xs, proceed x) :
    batch [] xs = ⟨xs.map Child.command, xs.map Child.record, .normal⟩ := by
  simpa [batch] using batchPrefix xs [] ok []

-- The wrapper iterates over the vararg count, not the length of a sparse
-- Lua table. Each output slot uses the first value of select(i,...).
theorem fillExact (past remaining : List String) :
    fill (past ++ remaining) (past.length + 1) remaining.length = remaining := by
  induction remaining generalizing past with
  | nil => rfl
  | cons a xs ih =>
    have tail := ih (past ++ [a])
    simp [fill, List.append_assoc] at tail ⊢
    exact tail

theorem luaPrintExact (args : List String) :
    luaPrint args = String.intercalate "\t" args := by
  unfold luaPrint
  rw [show fill args 1 args.length = args from fillExact [] args]

-- Reconnect the queue to the actual 90 ordinary catalog entries.
-- Acknowledging a different key cannot unblock any of those entries,
-- including when the current queue contains other settled commands.
open Runtime.Admission

theorem queueToGate (q : List Nat) (xs : List Attempt) (x : AtBoundary)
    (live : x.receipt = (consume q xs).head?.isSome)
    (miss : ¬ q.Sublist ((xs.filter Attempt.durable).map Attempt.id))
    (c : Contract) (hc : c ∈ entries) (write : c.kind = .write) :
    Runtime.Admission.observed c x = .blocked true ∧ expected c x = .blocked true := by
  have noBatch := List.all_eq_true.mp batchClass c hc
  simp [write] at noBatch
  obtain ⟨ro,io,_⟩ := ordinaryWrite c hc write
  rw [← decisionExact c hc]
  simp [Runtime.Admission.observed,write,noBatch,ro,io,live,queueBarrier q xs _ _ miss]

theorem sqlToQueue (q : List Nat) (a : Attempt) (unique : q.Nodup) :
    sqlAck q a = ackQueue q a := by
  rw [queueExact]
  cases q with
  | nil => simp [sqlAck]
  | cons n ns =>
    have ne := (List.nodup_cons.mp unique).1
    by_cases same : n = a.id
    · subst n
      have keep : ns.filter (fun k => k != a.id) = ns := by
        apply List.filter_eq_self.mpr
        intro k hk
        simp
        exact fun eq => ne (eq ▸ hk)
      cases v : a.valid <;> cases f : a.finish <;>
        simp [sqlAck,pythonAckReject,Attempt.durable,v,f,keep]
    · simp [sqlAck,pythonAckReject,same]

theorem sqlTrace (q : List Nat) (xs : List Attempt) (unique : q.Nodup) :
    xs.foldl sqlAck q = consume q xs := by
  induction xs generalizing q with
  | nil => rfl
  | cons a xs ih =>
    have fresh : (sqlAck q a).Nodup := by
      unfold sqlAck
      split
      · exact unique
      · exact unique.filter _
    rw [List.foldl_cons,ih _ fresh,sqlToQueue _ _ unique,consume]

theorem ackImplementation (n : Nat) (ns : List Nat) (xs : List Attempt)
    (unique : (n :: ns).Nodup)
    (wrong : ∀ a ∈ xs, a.id ≠ n ∨ a.durable = false)
    (x : AtBoundary) (live : x.receipt = (xs.foldl sqlAck (n :: ns)).head?.isSome)
    (c : Contract) (hc : c ∈ entries) (write : c.kind = .write) :
    xs.foldl sqlAck (n :: ns) = n :: ns ∧
    Runtime.Admission.observed c x = .blocked true ∧ expected c x = .blocked true := by
  rw [sqlTrace _ _ unique] at live ⊢
  have missing : ¬ (n :: ns).Sublist ((xs.filter Attempt.durable).map Attempt.id) := by
    intro sub
    obtain ⟨a,ha,eq⟩ := List.mem_map.mp (sub.subset (List.mem_cons_self ..))
    obtain ⟨mem,valid⟩ := List.mem_filter.mp ha
    exact Bool.noConfusion (valid.symm.trans ((wrong a mem).resolve_left (fun ne => ne eq)))
  refine ⟨?_,queueToGate _ _ x live missing c hc write⟩
  clear live missing
  induction xs with
  | nil => rfl
  | cons a xs ih =>
    have no : (a.durable && (n :: ns).head? == some a.id) = false := by
      rcases wrong a (by simp) with eq | eq
      · simp [Ne.symm eq]
      · simp [eq]
    rw [consume,queueExact,no]
    exact ih (fun b hb => wrong b (by simp [hb]))

-- Arbitrary well-classified formatter calls compose with the stream loop.
-- A sentinel line is a protocol delimiter, not application output.
def output (sentinel : String → Bool) (args : List String) : Msg :=
  ⟨false,false,true,sentinel (luaPrint args),luaPrint args⟩

def done : Msg := ⟨false,true,false,false,""⟩

theorem luaToPython (prints : List (List String)) (sentinel : String → Bool)
    (late : List Msg) :
    collect [] (prints.map (output sentinel) ++ done :: late) =
      some ((prints.map (String.intercalate "\t")).filter (fun x => !sentinel x)) := by
  apply (streamExact ..).mpr
  refine ⟨prints.map (output sentinel),done,late,rfl,?_,rfl,rfl,?_⟩
  · simp [middle,output]
  · induction prints with
    | nil => rfl
    | cons args more ih =>
      simp only [List.map_cons,List.filter_cons,List.nil_append] at *
      simp [output,emits,luaPrintExact] at *
      split <;> simp_all

theorem routeExact (nul : Bool) (code : String) (ctx : Context) :
    target nul code ctx =
      (if nul || ctx == .invalid then none else some (ctx,code)) := by
  cases nul <;> cases ctx <;> rfl

theorem singleAttempt (nul : Bool) (code : String) (ctx : Context) (exit : WireExit) :
    (runLua nul code ctx exit).1.length ≤ 1 ∧
    (∀ request ∈ (runLua nul code ctx exit).1,
        nul = false ∧ ctx ≠ .invalid ∧ request = (ctx,code)) := by
  cases exit <;> cases nul <;> cases ctx <;> simp [runLua,target]

theorem luaResponse (nul : Bool) (code value : String) (ctx : Context) (exit : WireExit) :
    (runLua nul code ctx exit).2 = some value ↔
      nul = false ∧ ctx ≠ .invalid ∧
      ∃ pre last late, exit = .frames (pre ++ last :: late) ∧
        (∀ f ∈ pre, middle f) ∧ last.error = false ∧ last.done = true ∧
        render ((pre.filter emits).map Msg.value) = value := by
  cases exit with
  | beforeSend | interrupted =>
    simp [runLua,routeExact]
    split <;> simp
  | frames xs =>
    by_cases h : nul = false ∧ ctx ≠ .invalid
    · simp only [runLua,routeExact,h.1,beq_eq_false_iff_ne.mpr h.2]
      simp [Option.map_eq_some_iff,streamExact,h.2]
      constructor
      · rintro ⟨_,⟨pre,last,eq,m,e,d,rfl⟩,out⟩
        exact ⟨pre,last,eq,m,e,d,out⟩
      · rintro ⟨pre,last,eq,m,e,d,out⟩
        exact ⟨_,⟨pre,last,eq,m,e,d,rfl⟩,out⟩
    · cases nul <;> simp_all [runLua,routeExact]

theorem printedResponse (ctx : Context) (valid : ctx ≠ .invalid)
    (code : String) (prints : List (List String)) (sentinel : String → Bool) (late : List Msg) :
    runLua false code ctx (.frames (prints.map (output sentinel) ++ done :: late)) =
      ([(ctx,code)], some (render ((prints.map (String.intercalate "\t")).filter
        (fun x => !sentinel x)))) := by
  simp [runLua,routeExact,valid,luaToPython]

#print axioms routeExact
#print axioms singleAttempt
#print axioms luaResponse
#print axioms printedResponse

#print axioms queueToGate
#print axioms sqlToQueue
#print axioms sqlTrace
#print axioms ackImplementation
#print axioms luaToPython
#print axioms cancellationExact
#print axioms attemptedRetained
#print axioms retainTrace
#print axioms caughtThenSent
#print axioms queueExact
#print axioms queueSuffix
#print axioms queueBarrier
#print axioms journalStatusExact
#print axioms readAfterAck
#print axioms flaggedRead
#print axioms batchPrefix
#print axioms batchStop
#print axioms batchComplete
#print axioms fillExact
#print axioms luaPrintExact
-- Only committed arrivals are inputs at this interface. They can come from
-- any operation, including a diagnostic read confirming an older write.
-- The returned queue, not an independent flag, supplies the next boundary.
def insertReceipt (id : Nat) : List Nat → List Nat
  | [] => [id]
  | k :: ks => if id ∈ k :: ks then k :: ks else
      if id < k then id :: k :: ks else k :: insertReceipt id ks

theorem insertMem (id key : Nat) (q : List Nat) :
    key ∈ insertReceipt id q ↔ key = id ∨ key ∈ q := by
  induction q with
  | nil => simp [insertReceipt]
  | cons k ks ih =>
    simp [insertReceipt]
    split <;> simp_all
    split <;> simp_all
    grind

theorem insertUnique (id : Nat) (q : List Nat) (unique : q.Nodup) :
    (insertReceipt id q).Nodup := by
  induction q with
  | nil => simp [insertReceipt]
  | cons k ks ih =>
    simp only [insertReceipt]
    split
    · exact unique
    · split
      · apply List.nodup_cons.mpr
        exact ⟨by assumption,unique⟩
      · have h := List.nodup_cons.mp unique
        simp [insertMem,h,ih h.2]
        grind

theorem arrivalsUnique (q ids : List Nat) (unique : q.Nodup) :
    (ids.foldl (fun acc id => insertReceipt id acc) q).Nodup := by
  induction ids generalizing q with
  | nil => exact unique
  | cons id ids ih => exact ih _ (insertUnique id q unique)

theorem arrivalsKeep (q ids : List Nat) (key : Nat) (present : key ∈ q) :
    key ∈ ids.foldl (fun acc id => insertReceipt id acc) q := by
  induction ids generalizing q with
  | nil => exact present
  | cons id ids ih => exact ih _ ((insertMem ..).mpr (.inr present))

structure Boundary where
  contract : {c : Contract // c ∈ entries}
  facts : AtBoundary
  arrivals : List Nat

def Boundary.input (b : Boundary) (q : List Nat) : AtBoundary :=
  { b.facts with receipt := q.head?.isSome, delivery := q.head? }

def Boundary.transition (b : Boundary) (q : List Nat) :=
  let retained := if b.contract.val.kind == .ack then sqlAck q b.facts.attempt else q
  b.arrivals.foldl (fun acc id => insertReceipt id acc) retained

def Boundary.required (b : Boundary) (q : List Nat) :=
  let a := b.facts.attempt
  let retained := if b.contract.val.kind == .ack && a.durable && q.head? == some a.id
                  then q.tail else q
  b.arrivals.foldl (fun acc id => insertReceipt id acc) retained

theorem nextReceipt (b : Boundary) (q : List Nat) (unique : q.Nodup) :
    b.transition q = b.required q ∧ (b.transition q).Nodup := by
  constructor
  · unfold Boundary.transition Boundary.required
    simp only [sqlToQueue _ _ unique,queueExact]
    cases b.contract.val.kind == .ack <;> simp
  · apply arrivalsUnique
    unfold sqlAck
    split <;> first | exact unique | split <;> first | exact unique | exact unique.filter _

def replay (q : List Nat) : List Boundary → List Runtime.Admission.Decision × List Nat
  | [] => ([],q)
  | b :: bs =>
    let tail := replay (b.transition q) bs
    (Runtime.Admission.observed b.contract.val (b.input q) :: tail.1,tail.2)

def policy (q : List Nat) : List Boundary → List Runtime.Admission.Decision × List Nat
  | [] => ([],q)
  | b :: bs =>
    let tail := policy (b.required q) bs
    (expected b.contract.val (b.input q) :: tail.1,tail.2)

theorem receiptTrace (q : List Nat) (xs : List Boundary) (unique : q.Nodup) :
    replay q xs = policy q xs ∧ (replay q xs).2.Nodup := by
  induction xs generalizing q with
  | nil => exact ⟨rfl,unique⟩
  | cons b bs ih =>
    obtain ⟨eq,fresh⟩ := nextReceipt b q unique
    obtain ⟨step,rest⟩ := ih _ fresh
    exact ⟨by rw [replay,policy,decisionExact _ b.contract.property,← eq,step],rest⟩

theorem retainedAcrossEntries (q : List Nat) (xs : List Boundary) (id : Nat)
    (present : id ∈ q)
    (noAck : ∀ b ∈ xs, b.contract.val.kind = .ack → b.facts.attempt.id ≠ id ∨ b.facts.attempt.durable = false) :
    id ∈ (replay q xs).2 := by
  induction xs generalizing q with
  | nil => exact present
  | cons b bs ih =>
    apply ih (b.transition q) _ (fun c hc => noAck c (by simp [hc]))
    apply arrivalsKeep
    split
    · rename_i ack
      have h := noAck b (by simp) (by simpa using ack)
      unfold sqlAck
      split
      · exact present
      · rename_i keep
        apply List.mem_filter.mpr
        refine ⟨present,?_⟩
        simp [Attempt.durable,pythonAckReject] at h keep ⊢
        grind
    · exact present

theorem unacknowledgedBlocks (q : List Nat) (xs : List Boundary) (id : Nat)
    (present : id ∈ q)
    (noAck : ∀ b ∈ xs, b.contract.val.kind = .ack → b.facts.attempt.id ≠ id ∨ b.facts.attempt.durable = false)
    (next : Boundary) (write : next.contract.val.kind = .write) :
    Runtime.Admission.observed next.contract.val (next.input (replay q xs).2) = .blocked true := by
  have still := retainedAcrossEntries q xs id present noAck
  obtain ⟨ro,io,_⟩ := ordinaryWrite _ next.contract.property write
  have noBatch := List.all_eq_true.mp batchClass _ next.contract.property
  simp [write] at noBatch
  cases h : (replay q xs).2 with
  | nil => simp [h] at still
  | cons => simp [Runtime.Admission.observed,Boundary.input,write,ro,io,noBatch,pythonReject]

#print axioms insertMem
#print axioms insertUnique
#print axioms arrivalsUnique
#print axioms arrivalsKeep
#print axioms nextReceipt
#print axioms receiptTrace
#print axioms retainedAcrossEntries
#print axioms unacknowledgedBlocks
-- ORDER BY id is stable when older requests finish later.
theorem insertOrdered (id : Nat) (q : List Nat) (sorted : q.Pairwise (· < ·)) :
    (insertReceipt id q).Pairwise (· < ·) := by
  induction q with
  | nil => simp [insertReceipt]
  | cons k ks ih =>
    obtain ⟨lower,tail⟩ := List.pairwise_cons.mp sorted
    simp only [insertReceipt]
    split
    · exact sorted
    · rename_i fresh
      split
      · rename_i smaller
        refine List.pairwise_cons.mpr ⟨?_,sorted⟩
        intro n mem
        rcases List.mem_cons.mp mem with rfl | rest
        · exact smaller
        · exact Nat.lt_trans smaller (lower _ rest)
      · refine List.pairwise_cons.mpr ⟨?_,ih tail⟩
        intro n mem
        rcases (insertMem ..).mp mem with rfl | rest
        · simp at fresh
          omega
        · exact lower _ rest

theorem traceOrdered (q : List Nat) (xs : List Boundary) (sorted : q.Pairwise (· < ·)) :
    (replay q xs).2.Pairwise (· < ·) := by
  induction xs generalizing q with
  | nil => exact sorted
  | cons b bs ih =>
    apply ih (b.transition q)
    have arrivals : ∀ ids start : List Nat, start.Pairwise (· < ·) →
        (ids.foldl (fun acc id => insertReceipt id acc) start).Pairwise (· < ·) := by
      intro ids
      induction ids with
      | nil => exact fun _ h => h
      | cons id ids go => exact fun _ h => go _ (insertOrdered id _ h)
    apply arrivals
    unfold sqlAck
    split
    · split
      · exact sorted
      · exact sorted.filter _
    · exact sorted

#print axioms insertOrdered
#print axioms traceOrdered
end Runtime.Effects
