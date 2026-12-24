import Entry
open Runtime.Data Runtime.Entry Runtime.Keywords Runtime.Ingress Runtime.Json Runtime.Bridge Runtime.Project

def resolve (v : Value) : Option String := do
  let .text tool := (original v).name | none
  let .object args := (original v).args | none
  let ps ← signatures.lookup tool
  let ys ← Runtime.Keywords.bind ps args
  let entry := selectEntry ⟨String.toUpper,String.toLower⟩ tool ys
  let [c] := entries.filter (·.name == entry) | none
  guard (publicName c == tool)
  return entry

def main (args : List String) : IO Unit := do
  let [cap] := args | throw (.userError "expected integer length limit")
  let input ← IO.getStdin
  repeat
    let line ← input.getLine
    if line.isEmpty then break
    let sdk := fun s => (parse (decodeText cap.toNat! s)).map original
    let result := (dispatch (codec cap.toNat! sdk) line.toUTF8).bind resolve
    IO.println (result.getD "-")
