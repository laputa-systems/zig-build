##! Python-compatible indented JSON with explicit object key order.

use python_json

## One field of an ordered JSON object.
export type Field = {key: Str, value: Any}
## An object whose keys are written in field order.
export type Obj = {fields: List[Field]}

pure indentation(depth: Int) -> Str {
  var text = ""
  for _ in range(depth) {
    text = text + "  "
  }
  text
}

proc render_fields(fields: List[Field], depth: Int) -> Result[Str, Error] {
  return Ok("{}") when fields.len() == 0
  let inner = indentation(depth + 1)
  var lines: List[Str] = []
  for field in fields {
    let value = render_value(field.value, depth + 1)?
    lines += [f"{inner}{python_json.render(field.key)?}: {value}"]
  }
  Ok("{\n" + lines.join(separator: ",\n") + "\n" + indentation(depth) + "}")
}

proc render_value(value: Any, depth: Int) -> Result[Str, Error] {
  match value {
    order is Obj => render_fields(order.fields, depth)
    null => Ok("null")
    flag is Bool => Ok(if flag { "true" } else { "false" })
    number is Int => Ok(f"{number}")
    number is Float => python_json.render(number)
    text is Str => python_json.render(text)
    items is List[Any] => {
      return Ok("[]") when items.len() == 0
      let inner = indentation(depth + 1)
      var lines: List[Str] = []
      for item in items {
        lines += [inner + render_value(item, depth + 1)?]
      }
      Ok("[\n" + lines.join(separator: ",\n") + "\n" + indentation(depth) + "]")
    }
    fields is Map[Any] => {
      let keys = fields.keys() |> sort |> collect()
      var ordered: List[Field] = []
      for key in keys {
        ordered += [Field(key:, value: fields.get(key)?)]
      }
      render_fields(ordered, depth)
    }
    else => Err(python_json.PythonJsonError.Unsupported("only JSON values can be written"))
  }
}

## Render top-level fields with two-space indentation and a trailing newline.
export proc render_document(fields: List[Field]) -> Result[Str, Error] {
  Ok(render_fields(fields, 0)? + "\n")
}

## Write an ordered JSON document atomically with the mode Python's NamedTemporaryFile leaves.
export proc write_json(path: Path, fields: List[Field]) [fs, error] -> Result[Unit, Error] {
  let text = render_document(fields)?
  let staged = fs.temp_sibling(path)?
  defer staged.remove(missing_ok: true)
  staged.write(text, mode: 0o600)?
  staged.rename(to: path, overwrite: true)?
  Ok(())
}
