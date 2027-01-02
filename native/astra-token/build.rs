use regex_syntax::hir::{Class, HirKind};
use std::{env, fs, path::PathBuf, process::Command};

// 固定 o200k_base 的 Unicode 分类。构建时展开，运行时不需要正则引擎的 DFA 缓存。
fn build_classes() {
    let mut classes = vec![0u8; 0x110000];
    let patterns = [
        r"\p{L}",
        r"\p{N}",
        r"\s",
        r"[\p{Lu}\p{Lt}\p{Lm}\p{Lo}\p{M}]",
        r"[\p{Ll}\p{Lm}\p{Lo}\p{M}]",
    ];
    for (i, pattern) in patterns.iter().enumerate() {
        let expr = regex_syntax::parse(pattern).unwrap();
        let HirKind::Class(Class::Unicode(set)) = expr.kind() else {
            panic!("invalid category")
        };
        for range in set.ranges() {
            for entry in &mut classes[range.start() as usize..=range.end() as usize] {
                *entry |= 1 << i;
            }
        }
    }
    fs::write(
        PathBuf::from(env::var_os("OUT_DIR").unwrap()).join("classes"),
        classes,
    )
    .unwrap();
}

fn main() {
    println!("cargo:rerun-if-changed=build_table.py");
    println!("cargo:rerun-if-changed=../../hud/context_mix.py");
    println!("cargo:rerun-if-changed=../../context-runtime/encoding");
    println!("cargo:rerun-if-env-changed=ASTRA_BUILD_PYTHON");
    let python = env::var_os("ASTRA_BUILD_PYTHON").unwrap_or_else(|| "python".into());
    let result = Command::new(python)
        .args(["-B", "-s", "build_table.py"])
        .arg(env::var_os("OUT_DIR").unwrap())
        .status()
        .expect("Python is required to prepare the offline vocabulary");
    assert!(result.success(), "Cannot prepare o200k_base");
    build_classes();
}
