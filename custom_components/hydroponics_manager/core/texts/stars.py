"""English templates (area: stars, stage 3D)."""

TEXTS: dict[str, str] = {
    "stars.catalogue_subset": "star catalogue: the HYG Database 4.1 (licence CC BY-SA 4.0), the {count} stars with a Yale Bright Star number and visual magnitude up to {limit_magnitude:g}; source, licence and selection rule are stored with the data",
    "stars.precession_meeus_rigorous": "the J2000.0 positions are precessed to the date with the rigorous method of Meeus, Astronomical Algorithms, 2nd ed., ch. 21",
    "stars.nutation_aberration_left_out": "nutation and annual aberration are left out (each below 0.01 degree); the sidereal time is the apparent one",
    "stars.proper_motion_left_out": "proper motion is left out (at most about {arcsec_per_year:g} arc seconds per year in this catalogue)",
    "stars.below_horizon_not_listed": "stars below the geometric horizon are not listed",
    "stars.site_not_set": "the site (latitude and longitude) is not set: no star position is calculated",
}
