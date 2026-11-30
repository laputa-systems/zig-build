; expect: accepted
; property: none
define void @write_twice(ptr %a, ptr %b) {
entry:
  store i64 1, ptr %a
  store i64 2, ptr %b
  ret void
}
define void @sequential_alias() {
entry:
  %p = alloca i64
  call void @write_twice(ptr %p, ptr %p)
  ret void
}
