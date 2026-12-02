struct Context<'a> {
    p: &'a i32,
}

fn set<'a>(ctx: &mut Context<'a>, p: &'a i32) {
    ctx.p = p;
}

fn main() {
    let spare = 0;
    let mut ctx = Context { p: &spare };
    let local = 7;
    set(&mut ctx, &local);
    println!("{}", ctx.p);
}
