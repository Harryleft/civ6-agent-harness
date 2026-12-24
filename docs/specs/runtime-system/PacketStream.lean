import Packets

namespace Runtime.Transport

theorem utf8Bytes (raw : ByteArray) (s : String) :
    String.fromUTF8? raw = some s ↔ s.toUTF8 = raw := by
  unfold String.fromUTF8?
  split
  · simp only [Option.some.injEq]
    constructor
    · rintro rfl; rfl
    · exact fun e => String.toByteArray_inj.mp e.symm
  · rename_i h
    simp only [reduceCtorEq,false_iff]
    rintro rfl
    exact h s.isValidUTF8

theorem trimExact (xs : List UInt8) : trimNul (xs ++ [0]) = xs := by
  simp [trimNul]

def Framed (p : Packet) (s : String) : Prop :=
  let n := p.lo.toNat + 256*p.mid.toNat + 65536*p.high.toNat + 16777216*p.top.toNat
  n ≤ 16777216 ∧ p.body.length = n ∧ s.toUTF8 = ⟨(trimNul p.body).toArray⟩

theorem packetExact (p : Packet) (s : String) :
    receive p = some s ↔ Framed p s := by
  have len : lengthLE p = p.lo.toNat + 256*p.mid.toNat + 65536*p.high.toNat +
      16777216*p.top.toNat := by unfold lengthLE; omega
  unfold receive Framed
  rw [len]
  split
  · rename_i h
    simp at h
    simp only [reduceCtorEq,false_iff]
    rintro ⟨le,eq,_⟩
    omega
  · rename_i h
    simp at h
    simp only [utf8Bytes,h.1,h.2,true_and]

theorem encodedPayload (p : Packet) (s : String)
    (size : p.body.length = lengthLE p) (cap : lengthLE p ≤ 16777216)
    (body : p.body = s.toUTF8.data.toList ++ [0]) :
    receive p = some s := by
  unfold receive
  rw [ite_eq_right (by simp [size,cap]),utf8Bytes,body,trimExact]

theorem splitRebuild (acc xs label rest : List Char) (ok : cut acc xs = some (label,rest)) :
    acc ++ xs = label ++ [':',' '] ++ rest := by
  induction acc, xs using cut.induct with
  | case1 => contradiction
  | case2 => simp [cut] at ok; simp [ok.1,ok.2]
  | case3 acc x xs h ih =>
    rw [cut] at ok
    · simpa using ih ok
    · exact h

theorem markerSafe (body label rest : List Char) (split : cut [] body = some (label,rest))
    (earlier : "CIVMCP|".toList <:+: label) : unlabel body = body := by
  simp only [unlabel,split,earlier,ite_true]

theorem outputOrigin (body : List Char) :
    unlabel body = body ∨ ∃ label, body = label ++ [':',' '] ++ unlabel body ∧
      ¬ "CIVMCP|".toList <:+: label ∧ cut [] body = some (label,unlabel body) := by
  cases h : cut [] body with
  | none => simp [unlabel,h]
  | some pair =>
    obtain ⟨label,rest⟩ := pair
    by_cases earlier : "CIVMCP|".toList <:+: label
    · exact .inl (markerSafe _ _ _ h earlier)
    · have eq : unlabel body = rest := by simp only [unlabel,h,earlier,ite_false]
      exact .inr ⟨label,by rw [eq]; simpa using splitRebuild _ _ _ _ h,earlier,by rw [eq]⟩

theorem taggedValue (token : String) (xs : List Char) (v : String) :
    emits (tagMessage token xs) = true ∧ (tagMessage token xs).value = v ↔
      xs = outTag token ++ v.toList ∧ v ≠ "---END---" := by
  simp only [emits,tagMessage,Bool.and_eq_true,List.isPrefixOf_iff_prefix,Bool.not_eq_true',
    beq_eq_false_iff_ne]
  constructor
  · rintro ⟨⟨⟨ys,rfl⟩,ok⟩,rfl⟩
    simp_all
  · rintro ⟨rfl,ok⟩
    simp [ok]

def Clean (p : Packet) (s : String) :=
  Framed p s ∧ ¬ "ERR:".toList <+: s.toList

theorem packetDone (token : String) (p : Packet) :
    (classifyPacket token p).done = true ↔ ∃ s, Clean p s ∧ textOf s = endTag token := by
  simp only [Clean,← packetExact,← List.isPrefixOf_iff_prefix]
  cases h : receive p with
  | none => simp [classifyPacket,h]
  | some s =>
    simp only [classifyPacket,h,Option.some.injEq,and_assoc,exists_eq_left']
    cases bad : "ERR:".toList.isPrefixOf s.toList <;> simp [tagMessage]

theorem packetValue (token : String) (p : Packet) (v : String) :
    emits (classifyPacket token p) = true ∧ (classifyPacket token p).value = v ↔
    ∃ s, Clean p s ∧ textOf s = outTag token ++ v.toList ∧ v ≠ "---END---" := by
  simp only [Clean,← packetExact,← List.isPrefixOf_iff_prefix]
  cases h : receive p with
  | none => simp [classifyPacket,h,emits]
  | some s =>
    simp only [classifyPacket,h,Option.some.injEq,and_assoc,exists_eq_left']
    cases bad : "ERR:".toList.isPrefixOf s.toList with
    | true => simp [emits]
    | false => simp [taggedValue]

theorem packetClean (token : String) (p : Packet) :
    (classifyPacket token p).error = false ↔ ∃ s, Clean p s := by
  simp only [Clean,← packetExact,← List.isPrefixOf_iff_prefix]
  cases h : receive p with
  | none => simp [classifyPacket,h]
  | some s =>
    simp only [classifyPacket,h,Option.some.injEq,exists_eq_left']
    cases "ERR:".toList.isPrefixOf s.toList <;> simp [tagMessage]

def runPackets (token : String) (ps : List Packet) :=
  collect [] (ps.map (classifyPacket token))

-- The prefix ends at the first matching, clean completion. Every output
-- line has a corresponding raw packet within this very prefix.
theorem packetTrace (token : String) (ps : List Packet) (result : List String)
    (ok : runPackets token ps = some result) :
    ∃ before last after s, ps = before ++ last :: after ∧
      Clean last s ∧ textOf s = endTag token ∧
      (∀ p ∈ before, ∃ t, Clean p t ∧ textOf t ≠ endTag token) ∧
      result = ((before.map (classifyPacket token)).filter emits).map Msg.value ∧
      ∀ v ∈ result, ∃ p ∈ before, ∃ t, Clean p t ∧
        textOf t = outTag token ++ v.toList ∧ v ≠ "---END---" := by
  obtain ⟨bs,m,es,eq,valid,_,done,rows⟩ :=
    (streamExact (ps.map (classifyPacket token)) [] result).mp ok
  obtain ⟨before,tail,rfl,rfl,rest⟩ := List.map_eq_append_iff.mp eq
  obtain ⟨last,after,rfl,rfl,rfl⟩ := List.map_eq_cons_iff.mp rest
  obtain ⟨s,clean,stop⟩ := (packetDone ..).mp done
  refine ⟨before,last,after,s,rfl,clean,stop,?_,rows,?_⟩
  · intro p mem
    obtain ⟨no,more⟩ := valid _ (List.mem_map.mpr ⟨p,mem,rfl⟩)
    obtain ⟨t,validPacket⟩ := (packetClean ..).mp no
    refine ⟨t,validPacket,fun closed => ?_⟩
    have early := (packetDone token p).mpr ⟨t,validPacket,closed⟩
    simp [early] at more
  · intro v mem
    rw [rows,List.nil_append] at mem
    obtain ⟨f,h,rfl⟩ := List.mem_map.mp mem
    obtain ⟨source,kept⟩ := List.mem_filter.mp h
    obtain ⟨p,member,rfl⟩ := List.mem_map.mp source
    exact ⟨p,member,(packetValue ..).mp ⟨kept,rfl⟩⟩

theorem cutPrefix (acc xs label rest : List Char) (ok : cut acc xs = some (label,rest)) :
    acc <+: label := by
  induction acc, xs using cut.induct with
  | case1 => contradiction
  | case2 => simp [cut] at ok; simp [ok.1]
  | case3 acc x xs h ih =>
    rw [cut] at ok
    · exact (List.prefix_append acc [x]).trans (ih ok)
    · exact h

theorem rawLabel (xs : List Char) :
    unlabel ("CIVMCP|".toList ++ xs) = "CIVMCP|".toList ++ xs := by
  cases eq : cut [] ("CIVMCP|".toList ++ xs) with
  | none => simp only [unlabel,eq]
  | some pair =>
    obtain ⟨label,rest⟩ := pair
    apply markerSafe _ _ _ eq
    have more : cut "CIVMCP|".toList xs = some (label,rest) := eq
    exact (cutPrefix _ _ _ _ more).isInfix

-- The value may contain arbitrary NULs, colons or entire quoted frames.
theorem rawValue (token value : String) :
    let s := "O" ++ String.singleton (Char.ofNat 0) ++ "CIVMCP|" ++ token ++ "|OUT|" ++ value
    let m := tagMessage token (textOf s)
    (emits m = true ∧ m.value = value) ↔ value ≠ "---END---" := by
  dsimp only
  rw [taggedValue]
  have body : textOf ("O" ++ String.singleton (Char.ofNat 0) ++ "CIVMCP|" ++ token ++ "|OUT|" ++ value) =
      outTag token ++ value.toList := by
    unfold textOf outTag
    simp only [String.toList_append,List.append_assoc]
    exact rawLabel (token.toList ++ ("|OUT|".toList ++ value.toList))
  rw [body]
  simp

end Runtime.Transport
