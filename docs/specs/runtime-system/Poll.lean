import Polling

namespace Runtime.Poll
open Runtime.Lang

-- The pcall success bit is independent of the returned primitive values.
-- In particular, nil and a numeric zero cannot certify a negative flag.
def NativeSafe (x : Native) : Prop :=
  x.ok = true ∧ x.scope = true ∧ x.present = true ∧ x.owner = true ∧
  x.active = .flag true ∧ x.complete = .flag true ∧
  x.processing = .flag false ∧ x.sent = .flag false ∧
  x.unready = .flag false ∧ x.allowed = .flag true ∧
  x.blockerKnown = true ∧ x.constantKnown = true ∧ x.equal = true ∧
  x.blocker = some false ∧ x.queued = some false ∧
  x.tactics.moves = some false ∧ x.tactics.attack = some false ∧
  x.numericMode = true ∧ x.numericSelection = true

theorem booleanReturn (v : V) :
    (asBool v).isSome = true ↔ v = .flag false ∨ v = .flag true := by
  cases v with
  | flag b => cases b <;> simp [asBool]
  | _ => simp [asBool]

theorem preflightLive (x : Native) (final : Bool) :
    permits x final = true ↔ NativeSafe x ∧ (final = true → x.selection = true) := by
  have h := (reasonExact x.blocker x.queued x.tactics.moves x.tactics.attack).2.2
  simp [permits,NativeSafe,booleanReturn,h]
  grind

theorem nativeSend (first last : Native) (b a installed scope : Bool) :
    submits first last b a installed scope = true ↔ NativeSafe first ∧
      b = true ∧ a = true ∧ installed = true ∧ NativeSafe last ∧
      last.selection = true ∧ scope = true := by
  simp [submits,preflightLive,and_assoc]

theorem nativeTactics (first last : Native) (b a installed scope : Bool)
    (sent : submits first last b a installed scope = true) :
    (last.tactics.auto_end_turn = some false ∨ last.tactics.allow_tactical_commands = some false ∨
      last.tactics.first_ready_unit_present = some false) ∧
    (last.tactics.city_range_turn_blocking = some false ∨ last.tactics.allow_tactical_commands = some false ∨
      last.tactics.city_range_notification = some false) := by
  obtain ⟨_,_,_,_,safe,_⟩ := (nativeSend ..).mp sent
  obtain ⟨_,_,_,_,_,_,_,_,_,_,_,_,_,_,_,moves,attack,_⟩ := safe
  exact ⟨(tacticalExact ..).2.2.mp moves,(tacticalExact ..).2.2.mp attack⟩

theorem inactiveExact (pending : Bool) (t : Nat) (c : Congress)
    (idle : c.session = false) :
    clearCongress pending t c = true ↔ c.clean = true ∧ c.turn = t ∧ c.stage = "NONE" ∧
      (c.receipt = "NONE" ∨ c.receipt = "FINISHED" ∨ (c.receipt = "REGISTERED" ∧ pending = false)) := by
  simp [clearCongress,idle,and_assoc,or_assoc]

theorem registrationOnly (t : Nat) (c : Congress) (reg : c.receipt = "REGISTERED") :
    clearCongress true t c = false := by
  simp [clearCongress,reg]

theorem currentPhase (t : Nat) (c : Congress) (ok : clearCongress true t c = true) :
    c.clean = true ∧ c.turn = t ∧ c.receipt ≠ "FAILED" ∧ c.receipt ≠ "STALE" ∧
      c.receipt ≠ "REGISTERED" ∧ c.receipt ≠ "VOTES_REQUESTED" ∧ c.receipt ≠ "SUBMIT_REQUESTED" := by
  simp [clearCongress] at ok
  grind

theorem emptyDiplomacy (rows : List String) :
    noSession rows = true ↔ rows = ["DIPLOMACY_NONE"] := by
  simp [noSession]

theorem emptyPopup (rows : List String) :
    noPopup rows = true ↔ rows = ["INFORMATION_POPUPS|DONE"] ∨
      rows = ["INFORMATION_POPUPS|DONE","---END---"] := by
  have single (xs : List String) (a : String) (h : xs.getLast? = some a) :
      xs = xs.dropLast ++ [a] := by
    obtain ⟨ys,rfl⟩ := List.getLast?_eq_some_iff.mp h
    simp
  constructor
  · unfold noPopup
    split
    · rename_i h
      simp only [beq_iff_eq,Bool.and_eq_true,List.isEmpty_iff]
      intro ⟨last,nil⟩
      have short := single _ _ last
      rw [nil] at short
      right
      rw [single rows _ (beq_iff_eq.mp h),short]
      rfl
    · simp only [beq_iff_eq,Bool.and_eq_true,List.isEmpty_iff]
      intro ⟨last,nil⟩
      left
      rw [single _ _ last,nil]
      rfl
  · rintro (rfl|rfl) <;> rfl

def ValidSuffix (signed : String → Option Int) (missions : List String) (xs : List String) : Prop :=
  xs = [] ∨ ∃ op due raw, xs = ["SPY",op,due,raw] ∧ op ≠ "TRAVEL" ∧ op ∈ missions ∧
    (due = "?" ∨ ∃ i, signed due = some i ∧ 0 ≤ i ∧ i ≤ 2147483647) ∧
    (raw = "?" ∨ ∃ i, signed raw = some i ∧ -2147483648 ≤ i ∧ i ≤ 2147483647)

theorem reopenExact (number : String → Option Nat) (signed : String → Option Int)
    (missions : List String) (token turn : String)
    (rows : List (List String)) (unit : Nat) :
    reopened number signed missions token turn rows = some unit ↔
      ∃ extra, rows = [["TURN_REOPENED",token,turn,"ENDTURN_BLOCKING_UNITS",toString unit] ++ extra] ∧
      ValidSuffix signed missions extra ∧
      number (toString unit) = some unit ∧ unit ≤ 4294967295 := by
  have valid (xs : List String) : reopenSuffix signed missions xs = true ↔ ValidSuffix signed missions xs := by
    unfold reopenSuffix
    split
    · simp [ValidSuffix]
    · simp [ValidSuffix,Option.any_eq_true,and_assoc]
    · simp [ValidSuffix]
      grind
  constructor
  · unfold reopened
    split
    · split
      · simp
      · rename_i fields
        simp [valid] at fields
        simp [Option.filter_eq_some_iff]
        grind
    · intro h; contradiction
  · rintro ⟨extra,rfl,suffix,parse,bound⟩
    simp [reopened,bound,(valid extra).mpr suffix]
    exact parse

def Good (s : Sample) : Prop :=
  s.active = .flag true ∧ s.complete = .flag true ∧ s.processing = .flag false ∧
  s.errors = false ∧ s.reason ≠ .unknown

theorem goodRead (s : Sample) : s.ready = .flag true ↔ Good s := by
  rw [Sample.ready,protectedFact,protectedFact,processingExact,(statusExact ..).1]
  simp only [Good,coreReady,Bool.and_eq_true,beq_iff_eq,boolOnly,Bool.not_eq_true',bne_iff_ne,and_assoc]

-- Local moves can be legitimate choices on a new turn. The two samples
-- must independently establish readiness, not identical local blockers.
def ProofAt (world : World) (before : Nat) (r : Round) : Prop :=
  ∃ after, before < after ∧
    r.initial.world = some world ∧ r.initial.turn = some after ∧ Good r.initial ∧
    r.phase.turn = after ∧ clearCongress true after r.phase = true ∧
    r.diplomacy = ["DIPLOMACY_NONE"] ∧
    (r.popups = ["INFORMATION_POPUPS|DONE"] ∨ r.popups = ["INFORMATION_POPUPS|DONE","---END---"]) ∧
    r.completed = true ∧ r.invalidated = false ∧
    r.last.world = some world ∧ r.last.turn = some after ∧ Good r.last

theorem confirmationWindow (world : World) (before : Nat) (r : Round) :
    confirm world before r = true ↔ ProofAt world before r := by
  simp only [confirm,Bool.and_eq_true,beq_iff_eq,advanceExact,goodRead,emptyDiplomacy,emptyPopup,
    Bool.not_eq_true',and_assoc]
  constructor
  · rintro ⟨⟨n,turn,later⟩,ready,scope,congress,dialog,popup,done,valid,w,t,ok⟩
    rw [turn,Option.getD_some] at congress
    exact ⟨n,later,scope,turn,ready,(currentPhase n _ congress).2.1,congress,dialog,popup,
      done,valid,w,t.trans turn,ok⟩
  · rintro ⟨n,later,scope,turn,ready,_,congress,dialog,popup,done,valid,w,t,ok⟩
    rw [turn]
    exact ⟨⟨n,rfl,later⟩,ready,scope,congress,dialog,popup,done,valid,w,t,ok⟩

-- The trace contains evaluations of the ordinary advance branch in
-- order. Earlier conflicting evidence is latched, even across retries.
def firstConfirmed (world : World) (before : Nat) : List Round → Option Round
  | [] => none
  | r :: rs =>
    if r.invalidated then none else
    if confirm world before r then some r else firstConfirmed world before rs

theorem coherentPrefix (world : World) (before : Nat) (rs : List Round) (r : Round) :
    firstConfirmed world before rs = some r ↔
    ∃ past rest, rs = past ++ r :: rest ∧
      (∀ p ∈ past, p.invalidated = false ∧ ¬ ProofAt world before p) ∧ ProofAt world before r := by
  induction rs with
  | nil => simp [firstConfirmed]
  | cons p rs ih =>
    constructor
    · intro h
      rw [firstConfirmed] at h
      split at h
      · contradiction
      · rename_i clean
        split at h
        · rename_i ok
          cases h
          exact ⟨[],rs,rfl,by simp,(confirmationWindow ..).mp ok⟩
        · rename_i bad
          obtain ⟨past,rest,rfl,prev,yes⟩ := ih.mp h
          refine ⟨p::past,rest,rfl,?_,yes⟩
          intro x mem
          rcases List.mem_cons.mp mem with rfl|tail
          · exact ⟨Bool.eq_false_iff.mpr clean,mt (confirmationWindow ..).mpr bad⟩
          · exact prev _ tail
    · rintro ⟨past,rest,eq,prev,yes⟩
      cases past with
      | nil =>
        simp only [List.nil_append,List.cons.injEq] at eq
        obtain ⟨rfl,rfl⟩ := eq
        have accepted := (confirmationWindow ..).mpr yes
        obtain ⟨_,_,_,_,_,_,_,_,_,_,valid,_⟩ := yes
        simp [firstConfirmed,valid,accepted]
      | cons x xs =>
        simp only [List.cons_append,List.cons.injEq] at eq
        obtain ⟨rfl,rfl⟩ := eq
        obtain ⟨valid,bad⟩ := prev p (by simp)
        rw [firstConfirmed,ite_eq_right (by simp [valid]),ite_eq_right (mt (confirmationWindow ..).mp bad)]
        exact ih.mpr ⟨xs,rest,rfl,fun y mem => prev y (by simp [mem]),yes⟩

def SameRead (v : Views) : Prop :=
  v.core.parseOK = true ∧ (∀ x ∈ v.core.seen, x = v.core.key) ∧
  v.core.label = v.core.turn ∧
  v.ui.parseOK = true ∧ (∀ x ∈ v.ui.seen, x = v.ui.key) ∧
  v.ui.label = v.core.label ∧ v.ui.turn = v.core.label ∧ v.ui.world = v.core.world ∧
  v.localOK = true ∧ v.changed = false ∧ v.turn = v.core.label ∧
  v.moves = v.tactics.moves ∧ v.attack = v.tactics.attack ∧
  v.reason = pyReason v.blocker v.queued v.moves v.attack

theorem sameReadExact (v : Views) : (sample v).errors = false ↔ SameRead v := by
  simp [sample,Packet.valid,SameRead,summaryExact,and_assoc]

theorem threeReads (v : Views) :
    Good (sample v) ↔ v.active = .flag true ∧ v.complete = .flag true ∧
      v.processing = .flag false ∧ SameRead v ∧
      localClass v.blocker v.queued v.moves v.attack ≠ .unknown := by
  unfold Good
  rw [sameReadExact]
  rfl

def phase (s : Sample) :=
  pyPhase (parseFlag (fact s.active)) (parseFlag (fact s.complete))
    (readUI s.processing) s.errors s.reason

theorem localClear (v : Views) :
    phase (sample v) = .text "LOCAL_READY" ↔
      v.active = .flag true ∧ v.complete = .flag true ∧ v.processing = .flag false ∧
      SameRead v ∧ v.blocker = some false ∧ v.queued = some false ∧
      v.moves = some false ∧ v.attack = some false := by
  change pyPhase (parseFlag (fact v.active)) (parseFlag (fact v.complete))
    (readUI v.processing) (sample v).errors (localClass v.blocker v.queued v.moves v.attack) = _ ↔ _
  rw [localReadyExact,sameReadExact]

def observed (initial last : Views) (r : Round) :=
  { r with initial := sample initial, last := sample last }

theorem matchingAdvance (world : World) (before : Nat) (a b : Views) (r : Round)
    (ok : confirm world before (observed a b r) = true) :
    SameRead a ∧ SameRead b ∧ a.core.world = world ∧ b.core.world = world ∧
      before < r.phase.turn ∧ a.turn = r.phase.turn ∧ b.turn = r.phase.turn := by
  obtain ⟨after,later,w,t,g,eq,_,_,_,_,_,w',t',g'⟩ := (confirmationWindow ..).mp ok
  have left := ((threeReads a).mp g).2.2.2.1
  have right := ((threeReads b).mp g').2.2.2.1
  simp only [observed,sample,Option.some.injEq] at w t eq w' t'
  refine ⟨left,right,w,w',?_,?_,?_⟩
  all_goals unfold SameRead at left right; grind

-- Join the trace witness to native readback. A later round cannot
-- contribute the second half of the selected evidence.
theorem traceEvidence (world : World) (before : Nat) (rs : List Round)
    (a b : Views) (r : Round)
    (h : firstConfirmed world before rs = some (observed a b r)) :
    SameRead a ∧ SameRead b ∧ a.core.world = world ∧ b.core.world = world ∧
      before < r.phase.turn ∧ a.turn = r.phase.turn ∧ b.turn = r.phase.turn := by
  obtain ⟨_,_,_,_,proof⟩ := (coherentPrefix ..).mp h
  exact matchingAdvance world before a b r ((confirmationWindow ..).mpr proof)

end Runtime.Poll
