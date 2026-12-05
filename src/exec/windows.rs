use std::ffi::{OsStr, OsString};
use std::iter::repeat_n;
use std::os::windows::ffi::{OsStrExt, OsStringExt};
use std::os::windows::process::CommandExt;
use std::path::Path;
use std::process::Command;

pub(super) fn command_with_quoted_args(original: &Command) -> Command {
    let mut command = Command::new(original.get_program());
    if let Some(directory) = original.get_current_dir() {
        command.current_dir(directory);
    }
    for (key, value) in original.get_envs() {
        if let Some(value) = value {
            command.env(key, value);
        } else {
            command.env_remove(key);
        }
    }

    let program = Path::new(original.get_program());
    let is_cmd = program.file_name().is_some_and(|name| {
        name.as_encoded_bytes().eq_ignore_ascii_case(b"cmd")
            || name.as_encoded_bytes().eq_ignore_ascii_case(b"cmd.exe")
    });
    let is_batch_file = program.extension().is_some_and(|extension| {
        extension.as_encoded_bytes().eq_ignore_ascii_case(b"bat")
            || extension.as_encoded_bytes().eq_ignore_ascii_case(b"cmd")
    });
    if is_cmd || is_batch_file {
        // Keep Rust's shell-specific escaping for cmd.exe and batch files.
        command.args(original.get_args());
    } else {
        // MSYS/Cygwin also interpret unquoted apostrophes and wildcards.
        // Quoting is neutral for the normal Windows C runtime argument parser.
        for argument in original.get_args() {
            command.raw_arg(quote_argument(argument));
        }
    }
    command
}

fn quote_argument(argument: &OsStr) -> OsString {
    let mut units = argument.encode_wide().peekable();
    let mut quoted = Vec::new();
    // MSYS collapses a UNC prefix inside quotes. Before the opening quote,
    // each pair of backslashes decodes to one in both MSYS and the native CRT.
    while units.next_if_eq(&u16::from(b'\\')).is_some() {
        quoted.extend([u16::from(b'\\'); 2]);
    }
    quoted.push(u16::from(b'"'));
    let mut backslashes = 0;
    for character in units {
        if character == u16::from(b'\\') {
            backslashes += 1;
        } else {
            let count = if character == u16::from(b'"') {
                2 * backslashes + 1
            } else {
                backslashes
            };
            quoted.extend(repeat_n(u16::from(b'\\'), count));
            quoted.push(character);
            backslashes = 0;
        }
    }
    quoted.extend(repeat_n(u16::from(b'\\'), 2 * backslashes));
    quoted.push(u16::from(b'"'));
    OsString::from_wide(&quoted)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn quotes_arguments_without_losing_windows_characters() {
        for (input, expected) in [
            ("", r#""""#),
            ("plain", r#""plain""#),
            ("hello'world'", r#""hello'world'""#),
            ("with space", r#""with space""#),
            (r#"a"b"#, r#""a\"b""#),
            (r"a\", r#""a\\""#),
            (r#"a\"b"#, r#""a\\\"b""#),
            ("*.txt", r#""*.txt""#),
            ("文件", r#""文件""#),
        ] {
            assert_eq!(quote_argument(OsStr::new(input)), OsStr::new(expected));
        }
        let input = OsString::from_wide(&[0xd800, 39, 92]);
        assert_eq!(
            quote_argument(&input),
            OsString::from_wide(&[34, 0xd800, 39, 92, 92, 34])
        );
    }

    #[test]
    fn preserves_leading_backslashes_in_msys_arguments() {
        for (input, expected) in [
            (r"\\server\share\file", r#"\\\\"server\share\file""#),
            (r"\\server\share'a\", r#"\\\\"server\share'a\\""#),
            (r"\\", r#"\\\\"""#),
        ] {
            assert_eq!(quote_argument(OsStr::new(input)), OsStr::new(expected));
        }
    }

    #[test]
    fn keeps_shell_arguments_for_rust_to_escape() {
        for program in ["cmd", "CMD.EXE", "script.bat", "folder/script.CMD"] {
            let mut original = Command::new(program);
            original.args(["/c", "echo", "a&b", "%PATH%", "line\nbreak"]);
            let prepared = command_with_quoted_args(&original);
            assert!(prepared.get_args().eq(original.get_args()));
        }
    }
}
