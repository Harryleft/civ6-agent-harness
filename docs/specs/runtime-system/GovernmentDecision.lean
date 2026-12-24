import GovernmentReceipt

namespace Runtime.GovernmentReceipt
open Runtime.Choices Runtime.Government Runtime.Observation Runtime.GovernmentRun
open Runtime.ChoiceOutput Runtime.Delivery Runtime.Data Runtime.Json

def TransitionAt (a : Choices.Input) (i : Intent) (r : Reading) : Prop :=
  let x := r.facts
  Requested a i.target ∧ i.operation = "change_government" ∧ Matches i r.ticket r.busy ∧
    x.request = i.target ∧ x.noop = r.ticket.noop ∧ BoundTarget x ∧
    (x.current ≠ x.target ∨ x.first ≠ some false) ∧ x.noop = false ∧ x.accepted ∧
    x.duration > 0 ∧ x.second = some true ∧ x.made ∧
    x.ending = x.turn + x.duration ∧ x.ending ≠ x.prior ∧ Considered x

theorem transitionAtRead (a : Choices.Input) (i : Intent) (r : Reading) :
    check a i r = some "started" ↔ TransitionAt a i r := by
  unfold check governmentOutcome TransitionAt
  split
  · rw [transitionExact,startedExact]
    simp_all [authenticExact,governmentInput,Matches] <;> grind
  · simp_all [authenticExact,governmentInput,Matches] <;> grind

def Started (v : Invocation) (noop : Bool) :=
  Admitted v ∧ ∃ idx hash, Eligible v.native.prepare v.intent.target idx hash noop ∧
    ∃ prior r rest, v.reads.map (classifyRead v.scope) = prior ++ .sample r :: rest ∧
      (∀ u ∈ prior, Retry (fun p => check v.input v.intent (link v.native idx hash noop p)) u) ∧
      TransitionAt v.input v.intent (link v.native idx hash noop r)

theorem governmentStarted (v : Invocation) (key : Allowed v.intent.token) (wire : source v)
    (noop : Bool) :
    run v = some ("started",noop) ↔ Started v noop := by
  unfold run Started
  have admission := governmentAdmission v
  by_cases pass : permitted v = true
  · have target := ((admission.mp pass).2.2.2.2.1)
    simp only [pass,guard,↓reduceIte,Bind.bind,← governmentPreflight,admission.mp pass,true_and]
    cases eq : preflight v.native.prepare v.intent.target with
    | none => simp
    | some shape =>
      obtain ⟨idx,hash,same⟩ := shape
      rw [nativePolling _ _ _ _ (link v.native idx hash same) key target (wire _ _ _ eq)]
      simp only [Option.bind_some,Option.bind_eq_some_iff,pure,Option.some.injEq,Prod.mk.injEq,
        firstEvidence]
      cases same <;> cases noop <;> simp [transitionAtRead,and_assoc]
  · have denied : ¬Admitted v := mt admission.mpr pass
    simp [pass,guard,denied,failure]

theorem phaseRange (v : Invocation) (s : String) (noop : Bool) (h : run v = some (s,noop)) :
    s = "confirmed" ∨ s = "started" := by
  have range (rs : List GovernmentRun.Attempt) (ok : GovernmentRun.execute v.intent v.scope rs = some s) :
      s = "confirmed" ∨ s = "started" := by
    induction rs with
    | nil => simp [GovernmentRun.execute] at ok
    | cons p rs ih =>
      rw [GovernmentRun.execute] at ok
      split at ok
      · contradiction
      dsimp only at ok
      split at ok
      · contradiction
      split at ok
      · unfold parse at ok
        cases h : Transport.runPackets p.wire p.packets with
        | none => simp [h] at ok; exact ih ok
        | some lines =>
          cases phase : GovernmentWire.readPhase v.intent.token v.intent.target lines with
          | none => simp [h,phase] at ok; exact ih ok
          | some k => cases k <;> simp [h,phase,GovernmentWire.phaseText] at ok <;> grind
      · exact ih ok
  simp only [run,Bind.bind,Option.bind_eq_some_iff,pure,Option.some.injEq,Prod.mk.injEq] at h
  obtain ⟨_,_,_,_,_,ok,rfl,_⟩ := h
  exact range _ ok

theorem noDecision (v : Invocation) (key : Allowed v.intent.token) (wire : source v) :
    run v = none ↔ ∀ noop, ¬ Confirmed v noop ∧ ¬ Started v noop := by
  simp only [← governmentResult v key wire,← governmentStarted v key wire]
  cases eq : run v with
  | none => simp
  | some pair =>
    obtain ⟨s,n⟩ := pair
    rcases phaseRange _ _ _ eq with rfl | rfl <;> simp

theorem governmentCalls (v : Invocation) (key : Allowed v.intent.token) (wire : source v)
    (noop : Bool) (yes : run v = some ("confirmed",noop)) :
    Requested v.input v.intent.target ∧ v.native.acknowledgeReturned ∧
      ∃ idx hash, v.native.prepare.index = some idx ∧ v.native.prepare.hash = some hash ∧
        ((v.native.prepare.current = some idx ∧ effects v.native.prepare v.intent.target false v.native.returned = [.consider]) ∨
         (v.native.prepare.current ≠ some idx ∧ v.native.returned ∧
          effects v.native.prepare v.intent.target false v.native.returned = [.change hash,.consider])) := by
  obtain ⟨_,idx,hash,ok,rest⟩ := (governmentResult v key wire noop).mp yes
  exact freshCalls _ _ _ (v.reads.map (classifyRead v.scope)) ((freshEffect ..).mpr ⟨idx,hash,noop,ok,rest⟩)

-- Parse the two actual captures, preserving their values through Python int.
def captures (target detail : String) : Int × Int :=
  let tail := detail.toList.drop ("target:" ++ target ++ ",anarchy_until:").toList.length
  let endDigits := tail.takeWhile Char.isDigit
  let count := (tail.dropWhile Char.isDigit).drop ",remaining:".toList.length
  (decimal endDigits,decimal count)

theorem intervalValues (target : String) (finish duration : DecimalPrint) :
    captures target (detailText target finish duration) =
      ((baseTen finish.text.toList : Int),(baseTen duration.text.toList : Int)) := by
  have all := (printedDigits finish).2.2
  unfold captures detailText
  generalize ("target:" ++ target ++ ",anarchy_until:") = marker
  simp only [String.toList_append,List.drop_left,List.takeWhile_append_of_pos all,
    List.dropWhile_append_of_pos all]
  have comma (xs : List Char) :
      (",remaining:".toList ++ xs).takeWhile Char.isDigit = [] ∧
      (",remaining:".toList ++ xs).dropWhile Char.isDigit = ",remaining:".toList ++ xs := by
    exact ⟨rfl,rfl⟩
  rw [(comma _).1,(comma _).2,List.append_nil,List.drop_left,decimalExact,decimalExact]

end Runtime.GovernmentReceipt
