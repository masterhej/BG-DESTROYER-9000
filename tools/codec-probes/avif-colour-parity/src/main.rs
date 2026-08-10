//! Exhaustive, test-only comparison of the candidate and independent RGB paths.
//!
//! It has no AVIF files, paths, fixture input, output directory, or production
//! dependency. The caller must supply both sealed native build environments.

use bg_avif_libavif_aom_probe::{
    COLOUR_PARITY_HEIGHT, COLOUR_PARITY_PIXELS, COLOUR_PARITY_WIDTH,
    yuv444_to_rgb8_for_colour_parity,
};
use bg_avif_libgav1_probe::native::fixed_bt601_rgb8;
use sha2::{Digest, Sha256};
use std::error::Error;
use std::fmt::Write as _;

const CONTRACT: &str = "bgd-avif-colour-parity-exhaustive-v1";

#[derive(Clone, Copy, Default)]
struct TieEvidence {
    total: u64,
    minus_one: u64,
    exact: u64,
    plus_one: u64,
}

impl TieEvidence {
    fn observe(&mut self, candidate: u8, independent: u8) -> Result<(), String> {
        self.total += 1;
        match i16::from(candidate) - i16::from(independent) {
            -1 => self.minus_one += 1,
            0 => self.exact += 1,
            1 => self.plus_one += 1,
            difference => {
                return Err(format!(
                    "candidate tie behavior exceeded one byte: {difference}"
                ));
            }
        }
        Ok(())
    }
}

fn channel_tie(numerator: i64, denominator: i64) -> bool {
    numerator > 0
        && numerator < 255 * denominator
        && numerator.rem_euclid(denominator) * 2 == denominator
}

fn inputs() -> (Vec<u8>, Vec<u8>, Vec<u8>) {
    let mut y = vec![0; COLOUR_PARITY_PIXELS];
    let mut u = vec![0; COLOUR_PARITY_PIXELS];
    let mut v = vec![0; COLOUR_PARITY_PIXELS];
    let mut index = 0;
    for y_value in 0..=u8::MAX {
        for u_value in 0..=u8::MAX {
            for v_value in 0..=u8::MAX {
                y[index] = y_value;
                u[index] = u_value;
                v[index] = v_value;
                index += 1;
            }
        }
    }
    debug_assert_eq!(index, COLOUR_PARITY_PIXELS);
    (y, u, v)
}

fn hex(bytes: impl AsRef<[u8]>) -> String {
    let mut output = String::with_capacity(bytes.as_ref().len() * 2);
    for byte in bytes.as_ref() {
        write!(&mut output, "{byte:02x}").expect("writing to a String cannot fail");
    }
    output
}

fn run() -> Result<String, Box<dyn Error>> {
    if COLOUR_PARITY_WIDTH != 4096
        || COLOUR_PARITY_HEIGHT != 4096
        || COLOUR_PARITY_PIXELS != 256 * 256 * 256
    {
        return Err(
            "candidate colour bridge dimensions no longer cover exactly 256 cubed samples".into(),
        );
    }
    let (y, u, v) = inputs();
    let candidate = yuv444_to_rgb8_for_colour_parity(&y, &u, &v)?;
    if candidate.len() != COLOUR_PARITY_PIXELS * 3 {
        return Err("candidate colour bridge returned an unexpected RGB length".into());
    }
    let candidate_sha256 = Sha256::digest(&candidate);
    let mut independent_hasher = Sha256::new();
    let mut maximum_delta = 0_u8;
    let mut first_maximum = None;
    let mut ties = [
        TieEvidence::default(),
        TieEvidence::default(),
        TieEvidence::default(),
    ];
    for index in 0..COLOUR_PARITY_PIXELS {
        let y_value = y[index];
        let u_value = u[index];
        let v_value = v[index];
        let independent = fixed_bt601_rgb8(y_value, u_value, v_value);
        independent_hasher.update(independent);
        let candidate_pixel = &candidate[index * 3..index * 3 + 3];
        let cb = i64::from(u_value) - 128;
        let cr = i64::from(v_value) - 128;
        let numerators = [
            1000 * i64::from(y_value) + 1402 * cr,
            587000 * i64::from(y_value) - 202008 * cb - 419198 * cr,
            1000 * i64::from(y_value) + 1772 * cb,
        ];
        let denominators = [1000, 587000, 1000];
        for channel in 0..3 {
            let candidate_value = candidate_pixel[channel];
            let independent_value = independent[channel];
            let delta = candidate_value.abs_diff(independent_value);
            if delta > maximum_delta {
                maximum_delta = delta;
                first_maximum = Some((
                    y_value,
                    u_value,
                    v_value,
                    channel,
                    candidate_value,
                    independent_value,
                ));
            }
            if delta > 1 {
                return Err(format!(
                    "candidate colour delta exceeds one at YUV {y_value}/{u_value}/{v_value}, channel {channel}: candidate={candidate_value}, independent={independent_value}"
                ).into());
            }
            if channel_tie(numerators[channel], denominators[channel]) {
                ties[channel].observe(candidate_value, independent_value)?;
            }
        }
    }
    let independent_sha256 = independent_hasher.finalize();
    let (y_value, u_value, v_value, channel, candidate_value, independent_value) =
        first_maximum.unwrap_or((0, 0, 0, 0, 0, 0));
    Ok(format!(
        "{{\"candidate_rgb_sha256\":\"{}\",\"contract\":\"{}\",\"dimensions\":[{},{}],\"first_maximum\":[{},{},{},{},{},{}],\"independent_rgb_sha256\":\"{}\",\"maximum_channel_delta\":{},\"tie_behavior\":[[{},{},{},{}],[{},{},{},{}],[{},{},{},{}]],\"tuples\":{}}}",
        hex(candidate_sha256),
        CONTRACT,
        COLOUR_PARITY_WIDTH,
        COLOUR_PARITY_HEIGHT,
        y_value,
        u_value,
        v_value,
        channel,
        candidate_value,
        independent_value,
        hex(independent_sha256),
        maximum_delta,
        ties[0].total,
        ties[0].minus_one,
        ties[0].exact,
        ties[0].plus_one,
        ties[1].total,
        ties[1].minus_one,
        ties[1].exact,
        ties[1].plus_one,
        ties[2].total,
        ties[2].minus_one,
        ties[2].exact,
        ties[2].plus_one,
        COLOUR_PARITY_PIXELS,
    ))
}

fn main() {
    match run() {
        Ok(output) => println!("{output}"),
        Err(error) => {
            eprintln!("exhaustive AVIF colour parity failed: {error}");
            std::process::exit(70);
        }
    }
}
