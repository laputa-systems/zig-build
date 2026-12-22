##! Move a producer recipe onto the stuff Alpine repository.

## The pinned Alpine key line inserted after FROM.
export const ALPINE_KEY = "ADD --checksum=sha256:720a05ea4b6dbac75d19bb8fd9540e5083a429f0023aeb2bb08f19f97a1eb8dd https://mirror.17166969.xyz/current/alpine/keys/stuff-078fd572.rsa.pub /etc/apk/keys/stuff-078fd572.rsa.pub"
## The repositories every package install uses.
export const ALPINE_REPOSITORIES = "--repository=https://mirror.17166969.xyz/current/alpine/v3.24/main --repository=https://mirror.17166969.xyz/current/alpine/v3.24/community"
## The prefix of an Alpine package install line.
export const APK_ADD = "RUN apk add --no-cache"

## The producer recipe cannot be rewritten.
export error ProducerRecipeError = Failed

## Rewrite `recipe` to install packages from the stuff Alpine repository.
export proc serve_from_alpine_repository(recipe: Str) -> Result[Str, Error] {
  var lines = recipe.lines()
  var bases: List[Int] = []
  var installs: List[Int] = []
  for index in range(lines.len()) {
    let line = lines[index]
    if line.starts_with("FROM ") { bases += [index] }
    if line.starts_with(APK_ADD) { installs += [index] }
  }
  if bases.len() != 1 {
    return Err(ProducerRecipeError.Failed(f"producer recipe must have one FROM, found {bases.len()}"))
  }
  if installs.len() == 0 {
    return Err(ProducerRecipeError.Failed("producer recipe installs no Alpine packages"))
  }
  for index in installs {
    let line = lines[index]
    if !("--repository=" in line) {
      let suffix = line.byte_slice(APK_ADD.byte_len())
      lines[index] = f"{APK_ADD} {ALPINE_REPOSITORIES}{suffix}"
    } else if !(ALPINE_REPOSITORIES in line) {
      return Err(ProducerRecipeError.Failed(f"producer recipe line {index + 1} names another Alpine repository"))
    }
  }
  if !(ALPINE_KEY in lines) {
    lines = lines[0..bases[0] + 1] + [ALPINE_KEY] + lines[bases[0] + 1..]
  }
  Ok(lines.join(separator: "\n") + "\n")
}
