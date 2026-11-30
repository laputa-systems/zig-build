; expect: rejected
; property: mutating an owner during a live borrow violates ownership discipline; not LLVM UB
define i64 @borrow() {
entry:
  %x = alloca i64
  store i64 10, ptr %x
  %r = getelementptr i64, ptr %x, i64 0
  br label %next
next:
  store i64 20, ptr %x
  %v = load i64, ptr %r
  ret i64 %v
}
