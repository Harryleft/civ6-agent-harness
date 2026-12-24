import Receipt

namespace Runtime.WireEnvelope
open Runtime.Data

-- receipt.py checks the complete bodies of ResultText.__new__ and
-- result_tool.wire. The SDK takes over after CallToolResult construction.
inductive Reply (α : Type) where
  | direct (result : α)
  | structured (content : List Value) (fields : Value)

def encode (value : α) (toText : α → String) (outcome : Option Value) (id : Option Nat) : Reply α :=
  if outcome.isNone && id.isNone then .direct value
  else
    let text := toText value
    let fields := [("result",Value.text text)]
    let fields := match outcome with | none => fields | some v => fields ++ [("outcome",v)]
    let fields := match id with | none => fields | some n => fields ++ [("runtime_receipt",.integer n)]
    .structured [.object [("type",.text "text"),("text",.text text)]] (.object fields)

theorem passthrough (value other : α) (toText : α → String) (body : Option Value) (id : Option Nat) :
    encode value toText body id = .direct other ↔ body = none ∧ id = none ∧ value = other := by
  cases body <;> cases id <;> simp [encode]

theorem structuredFields (value : α) (toText : α → String) (body : Option Value) (id : Option Nat)
    (content : List Value) (fields : Value)
    (sent : encode value toText body id = .structured content fields) :
    content = [.object [("type",.text "text"),("text",.text (toText value))]] ∧
      fields.field "result" = .text (toText value) ∧
      fields.has "outcome" = body.isSome ∧ fields.field "outcome" = body.getD .null ∧
      fields.has "runtime_receipt" = id.isSome ∧
      fields.field "runtime_receipt" = (id.map (fun n => Value.integer n)).getD .null := by
  cases body <;> cases id <;> simp [encode] at sent <;>
    obtain ⟨rfl,rfl⟩ := sent <;> exact ⟨rfl,rfl,rfl,rfl,rfl,rfl⟩

theorem structuredReceipt (text : String) (body : Value) (id : Nat) :
    encode text (fun t => t) (some body) (some id) =
      .structured [.object [("type",.text "text"),("text",.text text)]]
        (.object [("result",.text text),("outcome",body),("runtime_receipt",.integer id)]) := by
  rfl

end Runtime.WireEnvelope
