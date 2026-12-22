##! Read the qualified lock's LLVM producer revision.

use lock_text

## The lock file does not hold the expected producer pin.
export error ProducerPinError = Failed

## Return the pinned producer revision, or null when the lock pins none yet.
export proc load_producer_revision(path: Path) -> Result[Str?, Error] {
  let text = path.read_text()?
  let document = match lock_text.decode_json(path, text) {
    Ok(value) => value
    Err(lock_text.LockDocumentError.Invalid {reason}) => {
      let detail = reason.replace("invalid JSON: ", with: "")
      return Err(ProducerPinError.Failed(detail))
    }
    Err(failure) => { return Err(failure) }
  }
  let fields = match document {
    object is Map[Any] => object
    else => { return Err(ProducerPinError.Failed("qualified.lock.json must contain an object")) }
  }
  let revision = fields.get("producer_revision") ?? null
  match revision {
    null => Ok(null)
    text is Str => {
      return Ok(null) when text == ""
      if !rx"^[0-9a-f]{40}$".matches(text) {
        return Err(ProducerPinError.Failed("qualified.lock.json producer_revision must be a full lowercase commit ID"))
      }
      Ok(text)
    }
    else => Err(ProducerPinError.Failed("qualified.lock.json producer_revision must be a full lowercase commit ID"))
  }
}
