import GovernmentLedger

namespace Runtime.Json
open Runtime.Data Runtime.Choices

-- ensure_ascii=False for strings without C0 controls. Quotation marks
-- and backslashes are still escaped, including at the end of a key.
def Printable (s : String) := ∀ c ∈ s.toList, 32 ≤ c.toNat

theorem encodedBody (cs rest : Chars) (h : ∀ c ∈ cs, 32 ≤ c.toNat) :
    Spells (literalBody cs ++ '"' :: rest) cs rest := by
  induction cs with
  | nil => exact .stop _
  | cons c cs ih =>
    have tail := ih (fun d m => h d (by simp [m]))
    have ok := h c (by simp)
    by_cases quote : c = '"'
    · subst c
      exact .more (by decide) rfl tail
    by_cases slash : c = '\\'
    · subst c
      exact .more (by decide) rfl tail
    simp only [literalBody,beq_eq_false_iff_ne.mpr quote,beq_eq_false_iff_ne.mpr slash,
      Bool.or_self,Bool.false_eq_true,↓reduceIte,List.cons_append]
    exact .more quote (by simp [piece,slash,quote,ok]) tail

def quotedText (s : String) := '"' :: (literalBody s.toList ++ ['"'])

theorem encodedToken (limit : Nat) (s : String) (ok : Printable s)
    (tail : Chars) (ts : List Token) (rest : Tokens limit tail ts) :
    Tokens limit (quotedText s ++ tail) (.atom (.text s) :: ts) := by
  have prod := Tokens.step (.str (encodedBody s.toList tail ok)) rest
  simpa only [quotedText,String.ofList_toList,List.cons_append,List.append_assoc,List.nil_append] using prod

def oneField (k s : String) :=
  String.ofList ('{' :: (quotedText k ++ ':' :: ' ' :: (quotedText s ++ ['}'])))

theorem encodedField (limit : Nat) (k s : String) (key : Printable k) (value : Printable s) :
    decodeText limit (oneField k s) = some (.object [(k,.text s)]) := by
  rw [documentExact]
  have stop : Tokens limit ['}'] [.stop] := Tokens.step (.delim rfl (by decide) rfl) .done
  have content := encodedToken limit s value _ _ stop
  have colon := Tokens.step (Segment.delim (c := ':') rfl (by decide) rfl)
    (Tokens.step (Segment.ws (c := ' ') rfl) content)
  have name := encodedToken limit k key _ _ colon
  have start := Tokens.step (Segment.delim (c := '{') rfl (by decide) rfl) name
  unfold Document oneField
  rw [String.toList_ofList]
  exact ⟨_,start,.object (.atom _ _) (.endObject _ _ _ _)⟩

end Runtime.Json

namespace Runtime.GovernmentReceipt
open Runtime.Json Runtime.ChoiceOutput Runtime.Choices

theorem requestColumn (v : Invocation) (j : JournalInput) (m : Metadata) (s : Journal.Stage)
    (ok : Allowed v.intent.target) (limit : Nat) :
    decodeText limit (pending v j m s).arguments =
      some (.object [("government_type",.text v.intent.target)]) := by
  have print : Printable v.intent.target := by
    intro c mem
    have h := List.all_eq_true.mp ok c mem
    simp [safe] at h
    omega
  have eq : (pending v j m s).arguments = oneField "government_type" v.intent.target := by
    apply String.toList_inj.mp
    simp only [pending,arguments,oneField,quotedText,String.toList_append,String.toList_ofList,List.cons_append,List.append_assoc,List.nil_append]
    rfl
  rw [eq]
  exact encodedField _ _ _ (by unfold Printable; decide) print

end Runtime.GovernmentReceipt
