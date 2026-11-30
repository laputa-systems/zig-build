; expect: rejected
; property: read through a reloaded alias after free
declare noalias ptr @malloc(i64)
declare void @free(ptr)
define i64 @reloaded_uaf() {
entry:
  %slot = alloca ptr
  %p = call noalias ptr @malloc(i64 8)
  store i64 42, ptr %p
  store ptr %p, ptr %slot
  call void @free(ptr %p)
  %q = load ptr, ptr %slot
  %v = load i64, ptr %q
  ret i64 %v
}
