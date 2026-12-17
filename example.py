import KompasLibrary


if __name__ == "__main__":
    library = KompasLibrary.connect()
    library.create_bracket(
        "output/my_angle_bracket.m3d",
        leg_x=40.0,
        leg_y=30.0,
        wall=5.0,
        depth=25.0,
    )
    library.create_bolt("output/my_hex_bolt.m3d")
