import GovernmentWire
import Channel

namespace Runtime.ChoiceOutput
open Runtime.Choices Runtime.Government Runtime.GovernmentWire Runtime.Transport

abbrev Allowed (s : String) := s.toList.all safe = true

def joinField (s body : String) := s ++ "|" ++ body

def fields (s : String) := (splitPipe s.toList).map String.ofList

theorem endField (s : String) (ok : Allowed s) : fields s = [s] := by
  have aux (cs : List Char) (valid : cs.all safe) : splitPipe cs = [cs] := by
    induction cs with
    | nil => rfl
    | cons c cs ih =>
      obtain ⟨head,rest⟩ := Bool.and_eq_true_iff.mp (by simpa only [List.all_cons] using valid : (safe c && cs.all safe) = true)
      have ne : c ≠ '|' := by intro eq; subst c; contradiction
      simp [splitPipe,ih rest]
  simp only [fields,aux _ ok,List.map_cons,List.map_nil,String.ofList_toList]

theorem nextField (s rest : String) (ok : Allowed s) :
    fields (joinField s rest) = s :: fields rest := by
  have eq : (joinField s rest).toList = s.toList ++ '|' :: rest.toList := by
    simp [joinField]
  simp only [fields,eq,pipeExact _ _ ok,List.map_cons,String.ofList_toList]

theorem prefixOn (tag tail pat : String) (enough : pat.toList.length ≤ tag.toList.length + 1) :
    (joinField tag tail).startsWith pat = (tag ++ "|").startsWith pat := by
  apply Bool.eq_iff_iff.mpr
  rw [String.startsWith_string_iff,String.startsWith_string_iff,List.prefix_iff_eq_take,List.prefix_iff_eq_take]
  unfold joinField
  rw [String.toList_append,List.take_append_of_le_length (by simpa using enough)]

def before (body : String) := joinField "ACTION_IDENTITY" body
def after (body : String) := joinField "CHOICE_IDENTITY" body
def request (tok : String) (x : Facts) :=
  joinField "CHOICE_REQUEST" (joinField tok (joinField (if x.noop then "true" else "false") x.request))
def reply (tok : String) (x : Facts) (label detail : String) :=
  joinField "CHOICE_CONFIRMED" (joinField tok (joinField "change_government"
    (joinField x.request (joinField label detail))))

def success (lo hi tok : String) (x : Facts) (label detail : String) :=
  [before lo,request tok x,reply tok x label detail,after hi]

theorem requestFields (tok : String) (x : Facts) (key : Allowed tok) (target : Allowed x.request) :
    fields (request tok x) = (emitted x tok "" "").2 := by
  unfold request
  rw [nextField _ _ (by decide),nextField _ _ key,nextField _ _ (by cases x.noop <;> decide),endField _ target]
  rfl

theorem replyFields (tok : String) (x : Facts) (label detail : String)
    (key : Allowed tok) (target : Allowed x.request) (code : Allowed label) (text : Allowed detail) :
    fields (reply tok x label detail) = (emitted x tok label detail).1 := by
  unfold reply
  rw [nextField _ _ (by decide),nextField _ _ key,nextField _ _ (by decide),
    nextField _ _ target,nextField _ _ code,endField _ text]
  rfl

theorem startsJoined (tag tail pat : String) :
    (joinField tag tail).startsWith pat =
      pat.toList.isPrefixOf ((tag ++ "|").toList ++ tail.toList) := by
  apply Bool.eq_iff_iff.mpr
  simp only [String.startsWith_string_iff,List.isPrefixOf_iff_prefix,joinField,String.toList_append]

set_option maxHeartbeats 1500000 in
theorem exactRows (lo hi tok : String) (x : Facts) (label detail : String)
    (key : Allowed tok) (target : Allowed x.request) (code : Allowed label) (text : Allowed detail) :
    GovernmentWire.Row (success lo hi tok x label detail) true (emitted x tok label detail).1 ∧
    GovernmentWire.Row (success lo hi tok x label detail) false (emitted x tok label detail).2 := by
  have req := requestFields tok x key target
  have res := replyFields tok x label detail key target code text
  unfold fields request at req
  unfold fields reply at res
  simp only [GovernmentWire.Row,success,before,after,request,reply,List.forall_mem_cons,
    Bool.false_eq_true,↓reduceIte,List.filter_cons,startsJoined]
  simp only [String.toList_append,List.append_assoc] at *
  simp [List.isPrefixOf_cons_cons] at *
  exact ⟨res,req⟩

-- The public %.0f format of a positive exactly representable integer.
-- Keep the value along with its digits; no lexical acceptance of the
-- surrounding player-choice response is assumed.
structure DecimalPrint where
  first : Char
  tail : List Char
  firstDigit : first.isDigit
  nonzero : first ≠ '0'
  digits : tail.all Char.isDigit

def DecimalPrint.text (p : DecimalPrint) := String.ofList (p.first :: p.tail)

theorem printedDigits (p : DecimalPrint) :
    positive p.text.toList ∧ Allowed p.text ∧ ∀ c ∈ p.text.toList, c.isDigit = true := by
  have digits : ∀ c ∈ p.text.toList, c.isDigit = true := by
    simpa only [← List.all_eq_true,DecimalPrint.text,String.toList_ofList,List.all_cons,
      p.firstDigit,Bool.true_and] using p.digits
  refine ⟨?_,List.all_eq_true.mpr ?_,digits⟩
  · simp [positive,DecimalPrint.text,p.firstDigit,p.nonzero,p.digits]
  · intro c member
    have good := digits c member
    have ne : c ≠ '|' := by intro eq; subst c; contradiction
    simp [Char.isDigit,UInt32.le_iff_toNat_le,ge_iff_le] at good
    simp [safe,ne]
    omega

def detailText (target : String) (finish duration : DecimalPrint) :=
  ("target:" ++ target ++ ",anarchy_until:") ++ (finish.text ++ (",remaining:" ++ duration.text))

theorem printedInterval (target : String) (finish duration : DecimalPrint) (ok : Allowed target) :
    Allowed (detailText target finish duration) ∧ interval target (detailText target finish duration) := by
  obtain ⟨pos,clear,all⟩ := printedDigits finish
  obtain ⟨positiveDuration,clearDuration,_⟩ := printedDigits duration
  constructor
  · simp only [Allowed,detailText,String.toList_append,List.all_append,clear,ok,clearDuration]
    decide
  · unfold interval detailText
    generalize ("target:" ++ target ++ ",anarchy_until:") = marker
    simp only [String.toList_append,List.drop_left,List.takeWhile_append_of_pos all,
      List.dropWhile_append_of_pos all]
    have comma (xs : List Char) :
        (",remaining:".toList ++ xs).takeWhile Char.isDigit = [] ∧
        (",remaining:".toList ++ xs).dropWhile Char.isDigit = ",remaining:".toList ++ xs := by
      exact ⟨rfl,rfl⟩
    rw [(comma _).1,(comma _).2]
    simp only [Bool.and_eq_true,List.isPrefixOf_iff_prefix,List.append_nil,List.drop_left]
    exact ⟨⟨⟨List.prefix_append ..,pos⟩,List.prefix_append ..⟩,positiveDuration⟩

def formatDetail (x : Facts) (label : String) (finish duration : DecimalPrint) :=
  if label == "GOVERNMENT_CHANGE_STARTED" then detailText x.request finish duration else x.request

def nativePrint (lo hi ticket : String) (x : Facts) (finish duration : DecimalPrint) (reason : String) :=
  match readback x with
  | none => [before lo,joinField "CHOICE_OBSERVED" (joinField ticket reason),"---END---",after hi]
  | some label => [before lo,request ticket x,reply ticket x label (formatDetail x label finish duration),
      "---END---",after hi]

theorem outputLabel (x : Facts) (label : String) (h : readback x = some label) :
    Allowed label := by
  unfold readback at h
  split at h
  · contradiction
  split at h
  · split at h
    · cases eq : x.noop <;> simp [eq] at h <;> subst label <;> decide
    · contradiction
  · split at h
    · simp at h; subst label; decide
    · contradiction

theorem printedRows (lo hi ticket : String) (x : Facts) (finish duration : DecimalPrint) (reason label : String)
    (h : readback x = some label) :
    (nativePrint lo hi ticket x finish duration reason).filter (· != "---END---") =
      success lo hi ticket x label (formatDetail x label finish duration) := by
  have clean (a b : String) (len : 9 < a.toList.length) : (joinField a b != "---END---") = true := by
    simp only [bne_iff_ne]
    intro eq
    have val := congrArg (fun s : String => s.toList.length) eq
    have n : "---END---".toList.length = 9 := by decide
    simp only [joinField,String.toList_append,List.length_append,n] at val
    omega
  simp only [nativePrint,h,success,before,after,request,reply,List.filter_cons,
    clean "ACTION_IDENTITY" _ (by decide), clean "CHOICE_REQUEST" _ (by decide),
    clean "CHOICE_CONFIRMED" _ (by decide), clean "CHOICE_IDENTITY" _ (by decide)]
  simp

open Runtime.Observation

-- This discharges GovernmentWire.Delivered from byte framing and the
-- two print statements, including a protected-call failure.
theorem printedDelivery (lo hi : String) (i : Intent) (r : Reading) (finish duration : DecimalPrint)
    (reason : String) (key : Allowed i.token) (target : Allowed r.facts.request) :
    Delivered i ⟨r,(nativePrint lo hi i.token r.facts finish duration reason).filter (· != "---END---")⟩ := by
  unfold Delivered
  dsimp only
  cases h : readback r.facts with
  | none =>
    let line := joinField "CHOICE_OBSERVED" (joinField i.token reason)
    refine ⟨line,List.mem_filter.mpr ⟨by simp [nativePrint,h,line],?_⟩,?_⟩
    · rw [bne_iff_ne]
      intro eq
      have lengths := congrArg (fun s : String => s.toList.length) eq
      simp [line,joinField] at lengths
    · exact String.startsWith_string_iff.mpr (by
        unfold line joinField
        rw [String.toList_append]
        exact List.prefix_append ..)
  | some label =>
    rw [printedRows _ _ _ _ _ _ _ _ h]
    let detail := formatDetail r.facts label finish duration
    obtain ⟨clear,valid⟩ := printedInterval _ finish duration target
    refine ⟨detail,?_,?_,exactRows _ _ _ _ _ _ key target (outputLabel _ _ h) ?_⟩
    · intro ne; simp [detail,formatDetail,ne]
    · intro eq; simpa [detail,formatDetail,eq] using valid
    · unfold formatDetail
      split <;> assumption

theorem framedChoice (a : Choices.Input) (i : Intent) (r : Reading) (lo hi reason token : String)
    (finish duration : DecimalPrint) (packets : List Transport.Packet) (complete : Bool)
    (key : Allowed i.token) (target : Allowed r.facts.request)
    (transport : Channel token (nativePrint lo hi i.token r.facts finish duration reason) packets complete) :
    ((runPackets token packets).bind fun lines => received a i ⟨r,lines⟩) =
      if complete then check a i r else none := by
  rw [channelExact _ _ _ _ transport]
  cases complete with
  | false => rfl
  | true => exact receivedSample a i _ (printedDelivery lo hi i r finish duration reason key target)

end Runtime.ChoiceOutput
