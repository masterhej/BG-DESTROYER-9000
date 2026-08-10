use std::{env, error::Error, path::PathBuf};

use bg_inference::GraphicsBackgroundRemover;

fn main() -> Result<(), Box<dyn Error>> {
    let mut arguments = env::args_os().skip(1);
    let input = arguments
        .next()
        .map(PathBuf::from)
        .ok_or("usage: graphics_cutout <input> <output> [strength]")?;
    let output = arguments
        .next()
        .map(PathBuf::from)
        .ok_or("usage: graphics_cutout <input> <output> [strength]")?;
    let strength = arguments
        .next()
        .map(|value| value.to_string_lossy().parse::<u8>())
        .transpose()?
        .unwrap_or(50);
    if arguments.next().is_some() || strength > 100 {
        return Err("strength must be an integer from 0 through 100".into());
    }

    let image = GraphicsBackgroundRemover.remove_background(&input, strength)?;
    image.save(output)?;
    Ok(())
}
