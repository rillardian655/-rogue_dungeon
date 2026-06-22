# rogue_dungeon.py
# Roguelike 2D Pygame — INFINITE MAP v8-lite
# - Fast "shader": half-res lightmap + optional cheap occlusion rays (no heavy polygon casting)
# - Player torch, magic/arrow/explosion lights, boss glow
# - Everything from v7: stamina sprint, dodge, depenetration, smaller minimap, FPS, HUD, boss bar, save/load
#
# Controls:
#   WASD / Arrows : move
#   SHIFT         : sprint (uses stamina)
#   SPACE         : sword (melee)
#   K             : bow
#   L             : magic (AOE)
#   J             : dodge / dash
#   M             : toggle minimap
#   ESC           : pause
#   R             : new seed
#   Q             : quit
#
# Run:
#   pip install pygame==2.6.0
#   python rogue_dungeon.py

import json, math, os, random, sys
from dataclasses import dataclass
from typing import Dict, List, Tuple
import pygame

# ==========================
# Constants
# ==========================
TILE_SIZE = 32
VIEW_W, VIEW_H = 25, 18
SCREEN_W, SCREEN_H = VIEW_W*TILE_SIZE, VIEW_H*TILE_SIZE

CHUNK_TILES = 48
FOV_RADIUS = 11

# Map gen
DRUNK_STEPS = CHUNK_TILES * CHUNK_TILES // 2
ROOM_TRIES  = 20
ROOM_MIN, ROOM_MAX = 5, 10

# Colors
WHITE=(240,240,240); BLACK=(10,10,10); GRAY=(60,60,70)
RED=(220,70,70); GREEN=(70,200,120); BLUE=(70,120,220)
YELLOW=(245,230,120); ORANGE=(235,150,60); PURPLE=(180,120,240)
CYAN=(120,230,230)

# Tiles
WALL=1; FLOOR=0; DOOR=2

# Player/enemy & damage (half-heart)
PLAYER_SPEED=130.0; PLAYER_SPRINT_MULT=1.5; PLAYER_RADIUS=12
INVINCIBLE_TIME=0.8
DMG_UNIT=0.5

ATTACK_COOLDOWN=0.35; ATTACK_TIME=0.16
ATTACK_RANGE=36; ATTACK_ARC_DEG=100

# Enemies (slower)
ENEMY_SPEED=62.0
ENEMY_HIT_DAMAGE=DMG_UNIT
ENEMY_CONTACT_RANGE=16; SPAWN_PER_CHUNK=10; ENEMY_MAX_HP=2

# Ranged
BOW_COOLDOWN=0.6; BOW_SPEED=280.0; BOW_TTL=1.4

# Magic tweaks
MAGIC_COOLDOWN=1.6
MAGIC_SPEED=260.0
MAGIC_TTL=1.5
MAGIC_AOE_RADIUS=88
MAGIC_KNOCKBACK=12.0
MAGIC_HITBOX=20

# Stamina
STAMINA_MAX = 100.0
STAMINA_REGEN = 22.0
STAMINA_DRAIN = 35.0
STAMINA_MIN_TO_SPRINT = 8.0

# Dodge / Dash
DODGE_COOLDOWN = 1.2
DODGE_DISTANCE = 120.0
DODGE_IFRAME   = 0.35
DODGE_STEPS    = 15
DODGE_PARTICLES = 14

# Boss
BOSS_KILL_THRESHOLD = 25
BOSS_HP = 40
BOSS_SPEED = 90.0
BOSS_CONTACT_DAMAGE = DMG_UNIT
BOSS_SHOT_COOLDOWN = (1.2, 1.8)
BOSS_SHOT_SPEED = 220.0
BOSS_SHOT_TTL   = 2.0

# Minimap (smaller)
MM_RADIUS_TILES=18
MM_SCALE=2
# Camera
CAM_LERP_SPEED=8.0

SAVE_FILE="savegame.json"

# --- Lighting (Lite) ---
LIGHTING_ENABLED = True
LIGHT_BASE = 120                  # global brightness (higher = brighter)
LIGHT_PLAYER_RADIUS = 160
LIGHT_BOSS_RADIUS   = 130
LIGHT_ARROW_RADIUS  = 80
LIGHT_MAGIC_RADIUS  = 110
LIGHT_EXPLOSION_EXTRA = 80

# Perf knobs
LIGHTMAP_SCALE = 0.5              # render lightmap at this scale, then upscale
LIGHT_MAX_LIGHTS = 8              # max lights considered per frame
LIGHT_OCCLUSION = True            # cheap ray-occluded lights
LIGHT_RAYS = 28                   # spokes
LIGHT_STEP_PX = 12                # world step per ray march (px)

# ==========================
# Util
# ==========================
rand=random.Random()
def clamp(v,a,b): return max(a,min(b,v))
def length(vx,vy): return math.hypot(vx,vy)
def norm(vx,vy):
    l=length(vx,vy)
    return (0.0,0.0) if l==0 else (vx/l, vy/l)
def hash_rng(seed:int,*args)->random.Random:
    h=seed
    for a in args: h=(h*0x9E3779B185EBCA87+hash(a))&0xFFFFFFFFFFFFFFFF
    return random.Random(h)

# ==========================
# Textures
# ==========================
class TextureBank:
    def __init__(self, seed=0):
        self.rng=random.Random(seed)
        self.floor_variants=[self._floor(i) for i in range(6)]
        self.wall_variants=[self._wall(i) for i in range(6)]
        self.door_tex=self._door()
        self.heart_full=self._heart("full")
        self.heart_half=self._heart("half")
        self.heart_empty=self._heart("empty")
        self.player_frames=self._player()
        self.slime_tex=self._slime()
        self.arrow_tex=self._arrow()
        self.magic_tex=self._magic()
        self.orb_tex=self._orb()

    def _floor(self,idx):
        surf=pygame.Surface((TILE_SIZE,TILE_SIZE))
        base=120+(idx*8)%20; surf.fill((base,base+8,base+12))
        for _ in range(20):
            x=self.rng.randint(0,TILE_SIZE-2); y=self.rng.randint(0,TILE_SIZE-2)
            c=clamp(130+self.rng.randint(-25,25),0,255)
            pygame.draw.rect(surf,(c,c,c),(x,y,2,2))
        return surf.convert()

    def _wall(self,idx):
        surf=pygame.Surface((TILE_SIZE,TILE_SIZE))
        base=70+(idx*7)%15; surf.fill((base,base,base+10))
        brick_h=TILE_SIZE//4
        for row in range(4):
            offset=(row%2)*(TILE_SIZE//6)
            for col in range(0,TILE_SIZE,TILE_SIZE//3):
                rx=clamp(col+offset,0,TILE_SIZE-1)
                pygame.draw.rect(surf,(base+10,base+10,base+20),(rx,row*brick_h,TILE_SIZE//3-2,brick_h-2),1)
        pygame.draw.rect(surf,(base-10,base-10,base),(0,0,TILE_SIZE,TILE_SIZE),2)
        return surf.convert()

    def _door(self):
        s=pygame.Surface((TILE_SIZE,TILE_SIZE)); s.fill((95,65,35))
        pygame.draw.rect(s,(60,40,22),(2,2,TILE_SIZE-4,TILE_SIZE-4),2)
        pygame.draw.circle(s,YELLOW,(TILE_SIZE-8,TILE_SIZE//2),3); return s.convert()

    def _heart(self,style):
        w,h=22,20; s=pygame.Surface((w,h),pygame.SRCALPHA)
        def draw(color,clip=None):
            t=pygame.Surface((w,h),pygame.SRCALPHA)
            pygame.draw.circle(t,color,(7,7),6); pygame.draw.circle(t,color,(15,7),6)
            pts=[(2,10),(11,19),(20,10)]; pygame.draw.polygon(t,color,pts)
            if clip:
                m=pygame.Surface((w,h),pygame.SRCALPHA); pygame.draw.rect(m,(255,255,255),clip)
                t.blit(m,(0,0),special_flags=pygame.BLEND_RGBA_MULT)
            s.blit(t,(0,0)); pygame.draw.polygon(s,(0,0,0),pts,1)
        if style=="full": draw(RED)
        elif style=="half": draw(RED,(0,0,w//2+1,h)); draw((120,60,60),(w//2+1,0,w,h))
        else: draw((120,60,60))
        return s

    def _player(self):
        frames={}; body=(215,225,255); outline=(70,90,180); accent=(240,240,255)
        for dir_idx in range(4):
            for f in range(2):
                s=pygame.Surface((TILE_SIZE,TILE_SIZE),pygame.SRCALPHA)
                pygame.draw.ellipse(s,body,(6,10,20,20)); pygame.draw.ellipse(s,outline,(6,10,20,20),2)
                pygame.draw.circle(s,body,(16,10),7); pygame.draw.circle(s,outline,(16,10),7,2)
                eyes=[(13,9),(19,9)] if dir_idx==0 else ([(13,8),(19,8)] if dir_idx==3 else ([(12,9),(16,9)] if dir_idx==1 else [(16,9),(20,9)]))
                for ex,ey in eyes: pygame.draw.circle(s,(0,0,0),(ex,ey),1)
                phase=-2 if f==0 else 2
                if dir_idx in (0,3):
                    pygame.draw.rect(s,outline,(10,28+phase,4,4)); pygame.draw.rect(s,outline,(18,28-phase,4,4))
                elif dir_idx==1:
                    pygame.draw.rect(s,outline,(8,28+phase,4,4)); pygame.draw.rect(s,outline,(14,28-phase,4,4))
                else:
                    pygame.draw.rect(s,outline,(18,28+phase,4,4)); pygame.draw.rect(s,outline,(24,28-phase,4,4))
                pygame.draw.circle(s,accent,(13,8),2)
                frames[(dir_idx,f)]=s.convert_alpha()
        return frames

    def _slime(self):
        s=pygame.Surface((TILE_SIZE,TILE_SIZE),pygame.SRCALPHA)
        pygame.draw.ellipse(s,(60,200,120),(4,8,TILE_SIZE-8,TILE_SIZE-10))
        pygame.draw.ellipse(s,(20,120,70),(4,8,TILE_SIZE-8,TILE_SIZE-10),3)
        pygame.draw.circle(s,(0,0,0),(TILE_SIZE//2-5,TILE_SIZE//2),2)
        pygame.draw.circle(s,(0,0,0),(TILE_SIZE//2+5,TILE_SIZE//2),2)
        return s.convert_alpha()

    def _arrow(self):
        s=pygame.Surface((18,6),pygame.SRCALPHA)
        pygame.draw.polygon(s,YELLOW,[(0,3),(12,0),(12,6)]); pygame.draw.rect(s,(90,60,20),(12,1,6,4))
        return s

    def _magic(self):
        s=pygame.Surface((16,16),pygame.SRCALPHA)
        pygame.draw.circle(s,PURPLE,(8,8),7)
        pygame.draw.circle(s,(255,255,255,90),(5,5),3)
        return s

    def _orb(self):
        s=pygame.Surface((10,10),pygame.SRCALPHA)
        pygame.draw.circle(s,(255,120,80),(5,5),4)
        pygame.draw.circle(s,(255,255,255,120),(3,3),2)
        return s

    def floor(self): return self.rng.choice(self.floor_variants)
    def wall(self):  return self.rng.choice(self.wall_variants)

# ==========================
# Chunk utils
# ==========================
def world_to_chunk(tx:int,ty:int)->Tuple[int,int,int,int]:
    cx=math.floor(tx/CHUNK_TILES); cy=math.floor(ty/CHUNK_TILES)
    lx=tx-cx*CHUNK_TILES; ly=ty-cy*CHUNK_TILES
    return cx,cy,lx,ly

@dataclass
class Chunk:
    grid:List[List[int]]
    explored:List[List[bool]]
    floor_tex:List[List[pygame.Surface]]
    wall_tex:List[List[pygame.Surface]]
    enemies:List[dict]

# ==========================
# Generator per-chunk
# ==========================
def border_open_positions(seed:int, axis:str, c:int)->List[int]:
    r=hash_rng(seed,'border',axis,c); count=3+r.randint(0,2); pos=set()
    while len(pos)<count: pos.add(r.randint(3,CHUNK_TILES-4))
    return sorted(pos)

def carve_room_rect(grid,x,y,w,h):
    for i in range(x,x+w):
        for j in range(y,y+h):
            if 0<i<CHUNK_TILES-1 and 0<j<CHUNK_TILES-1: grid[i][j]=FLOOR

def drunkard_walk(grid,rng,goals):
    starts=[(CHUNK_TILES//2,CHUNK_TILES//2)]+goals
    x,y=rng.choice(starts); carved=0; target=DRUNK_STEPS
    dirs=[(1,0),(-1,0),(0,1),(0,-1)]
    while carved<target:
        grid[x][y]=FLOOR; carved+=1
        if rng.random()<0.12: x,y=rng.choice(starts)
        dx,dy=rng.choice(dirs)
        x=clamp(x+dx,1,CHUNK_TILES-2); y=clamp(y+dy,1,CHUNK_TILES-2)

def degree4(grid,x,y):
    d=0
    if grid[x+1][y]!=WALL: d+=1
    if grid[x-1][y]!=WALL: d+=1
    if grid[x][y+1]!=WALL: d+=1
    if grid[x][y-1]!=WALL: d+=1
    return d

def connect_dead_ends_strong(grid, rng, passes=4):
    cx0, cy0 = CHUNK_TILES//2, CHUNK_TILES//2
    for _ in range(passes):
        changes=[]
        for x in range(2,CHUNK_TILES-2):
            for y in range(2,CHUNK_TILES-2):
                if grid[x][y]==WALL: continue
                if degree4(grid,x,y)<=1:
                    cand=[]
                    if grid[x+1][y]==WALL: cand.append((1,0))
                    if grid[x-1][y]==WALL: cand.append((-1,0))
                    if grid[x][y+1]==WALL: cand.append((0,1))
                    if grid[x][y-1]==WALL: cand.append((0,-1))
                    if not cand: continue
                    best=None; best_score=1e9
                    for dx,dy in cand:
                        nx,ny=x+dx,y+dy
                        score=abs(nx-cx0)+abs(ny-cy0)+rng.random()*0.5
                        if score<best_score: best_score=score; best=(nx,ny)
                    if best: changes.append(best)
        for nx,ny in changes:
            grid[nx][ny]=FLOOR

def generate_chunk(seed:int, tex:TextureBank, cx:int, cy:int, player_px:Tuple[int,int])->Chunk:
    rng=hash_rng(seed,'chunk',cx,cy)
    grid=[[WALL for _ in range(CHUNK_TILES)] for _ in range(CHUNK_TILES)]

    goals=[]
    for y in border_open_positions(seed,'v',cx):     goals.append((CHUNK_TILES-1,y))
    for y in border_open_positions(seed,'v',cx-1):   goals.append((0,y))
    for x in border_open_positions(seed,'h',cy):     goals.append((x,CHUNK_TILES-1))
    for x in border_open_positions(seed,'h',cy-1):   goals.append((x,0))

    drunkard_walk(grid,rng,goals)
    for _ in range(ROOM_TRIES):
        w=rng.randint(ROOM_MIN,ROOM_MAX); h=rng.randint(ROOM_MIN,ROOM_MAX)
        x=rng.randint(1,CHUNK_TILES-w-2); y=rng.randint(1,CHUNK_TILES-h-2)
        carve_room_rect(grid,x,y,w,h)

    for y in border_open_positions(seed,'v',cx):   grid[CHUNK_TILES-1][y]=FLOOR; grid[CHUNK_TILES-2][y]=FLOOR
    for y in border_open_positions(seed,'v',cx-1): grid[0][y]=FLOOR; grid[1][y]=FLOOR
    for x in border_open_positions(seed,'h',cy):   grid[x][CHUNK_TILES-1]=FLOOR; grid[x][CHUNK_TILES-2]=FLOOR
    for x in border_open_positions(seed,'h',cy-1): grid[x][0]=FLOOR; grid[x][1]=FLOOR

    if cx==0 and cy==0:
        cx0,cy0=CHUNK_TILES//2, CHUNK_TILES//2
        carve_room_rect(grid,cx0-3,cy0-3,7,7)
        for dx in range(-10,11): grid[cx0+dx][cy0]=FLOOR
        for dy in range(-10,11): grid[cx0][cy0+dy]=FLOOR

    connect_dead_ends_strong(grid, rng, passes=4)

    explored=[[False for _ in range(CHUNK_TILES)] for _ in range(CHUNK_TILES)]
    floor_tex=[[tex.floor() for _ in range(CHUNK_TILES)] for _ in range(CHUNK_TILES)]
    wall_tex =[[tex.wall()  for _ in range(CHUNK_TILES)] for _ in range(CHUNK_TILES)]

    enemies=[]
    erng=hash_rng(seed,'enemies',cx,cy)
    count=max(0, SPAWN_PER_CHUNK + erng.randint(-3,4))
    for _ in range(count):
        for __ in range(12):
            tx=erng.randint(2,CHUNK_TILES-3); ty=erng.randint(2,CHUNK_TILES-3)
            if grid[tx][ty]!=WALL:
                wx=(cx*CHUNK_TILES+tx)*TILE_SIZE + TILE_SIZE//2
                wy=(cy*CHUNK_TILES+ty)*TILE_SIZE + TILE_SIZE//2
                enemies.append({'x':wx,'y':wy,'hp':ENEMY_MAX_HP,
                                'speed':ENEMY_SPEED*(0.8+erng.random()*0.5),
                                'dead':False,'cx':cx,'cy':cy})
                break

    return Chunk(grid, explored, floor_tex, wall_tex, enemies)

# ==========================
# FOV & collision
# ==========================
def get_tile(game,tx:int,ty:int)->int:
    cx,cy,lx,ly=world_to_chunk(tx,ty)
    ch=game.get_or_make_chunk(cx,cy)
    return ch.grid[lx][ly]

def is_blocking(game,tx:int,ty:int)->bool:
    return get_tile(game,tx,ty)==WALL

def compute_fov(game,ptx:int,pty:int,radius:int):
    vis=set([(ptx,pty)])
    for ang in range(0,360,2):
        rad=math.radians(ang); dx=math.cos(rad); dy=math.sin(rad)
        x,y=ptx+0.5, pty+0.5
        for _ in range(radius*4):
            x+=dx*0.25; y+=dy*0.25
            tx,ty=int(x),int(y)
            vis.add((tx,ty))
            if is_blocking(game,tx,ty): break
    return vis

def rect_vs_walls(game,px:float,py:float,r:int)->bool:
    pts=[(px-r,py-r),(px+r,py-r),(px-r,py+r),(px+r,py+r),(px-r,py),(px+r,py),(px,py-r),(px,py+r)]
    for sx,sy in pts:
        tx,ty=int(sx)//TILE_SIZE, int(sy)//TILE_SIZE
        if is_blocking(game,tx,ty): return True
    return False

# Depenetration
def circle_rect_depenetration(cx, cy, r, rx, ry, rw, rh):
    closest_x = clamp(cx, rx, rx+rw)
    closest_y = clamp(cy, ry, ry+rh)
    dx = cx - closest_x; dy = cy - closest_y
    dist2 = dx*dx + dy*dy
    if dist2 < r*r - 1e-6:
        dist = math.sqrt(max(1e-12, dist2))
        if dist == 0:
            left_pen = (cx - rx); right_pen = (rx+rw - cx)
            top_pen = (cy - ry);  bot_pen   = (ry+rh - cy)
            pen=min(left_pen, right_pen, top_pen, bot_pen)
            if pen == left_pen: return (-(r), 0)
            if pen == right_pen: return (r, 0)
            if pen == top_pen: return (0, -(r))
            return (0, r)
        push = r - dist
        nx, ny = dx/dist, dy/dist
        return (nx*push, ny*push)
    return (0.0, 0.0)

def depenetrate_circle_against_walls(game, cx, cy, r, max_iters=8):
    px, py = cx, cy
    for _ in range(max_iters):
        moved = False
        min_tx = int((px - r)//TILE_SIZE) - 1
        max_tx = int((px + r)//TILE_SIZE) + 1
        min_ty = int((py - r)//TILE_SIZE) - 1
        max_ty = int((py + r)//TILE_SIZE) + 1
        total_dx, total_dy = 0.0, 0.0
        for tx in range(min_tx, max_tx+1):
            for ty in range(min_ty, max_ty+1):
                if is_blocking(game, tx, ty):
                    rx = tx*TILE_SIZE; ry = ty*TILE_SIZE
                    dx, dy = circle_rect_depenetration(px, py, r, rx, ry, TILE_SIZE, TILE_SIZE)
                    total_dx += dx; total_dy += dy
        if abs(total_dx) > 1e-6 or abs(total_dy) > 1e-6:
            px += total_dx; py += total_dy; moved = True
        if not moved: break
    return px, py

# ==========================
# Game
# ==========================
STATE_MENU,STATE_PLAYING,STATE_PAUSED,STATE_GAMEOVER=0,1,2,3

class Game:
    def __init__(self):
        pygame.init()
        pygame.display.set_caption("Rogue Dungeon — Infinite v8-lite")
        self.screen=pygame.display.set_mode((SCREEN_W,SCREEN_H))
        self.clock=pygame.time.Clock()
        self.font=pygame.font.SysFont("consolas",16)
        self.bigfont=pygame.font.SysFont("consolas",24,bold=True)
        self.seed=random.randrange(1<<30)
        self.show_minimap=True
        self.tex=TextureBank(self.seed)
        self.state=STATE_MENU; self.menu_sel=0
        self.has_save=os.path.exists(SAVE_FILE)
        self.visible=set()
        self.cam_x=0.0; self.cam_y=0.0
        self.projectiles=[]         # player bullets
        self.enemy_projectiles=[]   # boss bullets
        self.explosions=[]          # list of dicts
        self.dash_particles=[]      # wind particles

        self.boss=None              # dict or None
        self.boss_spawned=False

        # lighting cache (for scaled gradients)
        self._light_cache = {}      # radius(int) -> radial gradient surface

        self.reset_world()

    def reset_world(self):
        self.px=(CHUNK_TILES//2)*TILE_SIZE + TILE_SIZE//2
        self.py=(CHUNK_TILES//2)*TILE_SIZE + TILE_SIZE//2
        self.vx=self.vy=0.0; self.face_dx,self.face_dy=0,1
        self.max_hp=5.0; self.hp=self.max_hp
        self.hurt_timer=0.0
        self.attack_cooldown=0.0; self.attack_timer=0.0; self.attack_sweep_t=0.0
        self.walk_time=0.0
        self.bow_cd=0.0; self.magic_cd=0.0
        self.kill_count=0
        self.stamina = STAMINA_MAX; self.is_sprinting=False
        self.dodge_cd = 0.0

        self.chunks={}
        self.get_or_make_chunk(0,0)
        self.enemies=[]
        self.refresh_active_enemies()
        self.ensure_safe_spawn()
        self.cam_x=float(self.px); self.cam_y=float(self.py)
        self.projectiles.clear(); self.enemy_projectiles.clear()
        self.explosions.clear(); self.dash_particles.clear()
        self.boss=None; self.boss_spawned=False

    # Save/Load
    def save_game(self):
        with open(SAVE_FILE,"w") as f:
            json.dump({"seed":self.seed,"px":self.px,"py":self.py,"hp":self.hp,
                       "max_hp":self.max_hp,"kill_count":self.kill_count,
                       "stamina":self.stamina}, f)
        self.has_save=True

    def load_game(self):
        if not os.path.exists(SAVE_FILE): return False
        try:
            with open(SAVE_FILE,"r") as f: d=json.load(f)
            self.seed=int(d.get("seed",self.seed)); self.tex=TextureBank(self.seed)
            self.px=float(d.get("px",self.px)); self.py=float(d.get("py",self.py))
            self.hp=float(d.get("hp",self.hp)); self.max_hp=float(d.get("max_hp",self.max_hp))
            self.kill_count=int(d.get("kill_count",0))
            self.stamina=float(d.get("stamina", STAMINA_MAX))
            self.chunks.clear(); self.get_or_make_chunk(0,0); self.refresh_active_enemies()
            self.ensure_safe_spawn()
            self.cam_x,self.cam_y=self.px,self.py
            self.projectiles.clear(); self.enemy_projectiles.clear()
            self.explosions.clear(); self.dash_particles.clear()
            self.attack_cooldown=self.bow_cd=self.magic_cd=0.0
            self.boss=None; self.boss_spawned=False
            return True
        except Exception:
            return False

    def regen(self):
        self.seed=random.randrange(1<<30); self.tex=TextureBank(self.seed); self.reset_world()

    # Chunk/enemies
    def get_or_make_chunk(self,cx:int,cy:int)->Chunk:
        key=(cx,cy)
        if key not in self.chunks:
            chunk=generate_chunk(self.seed,self.tex,cx,cy,(self.px,self.py))
            self.chunks[key]=chunk
        return self.chunks[key]

    def refresh_active_enemies(self):
        ptx,pty=int(self.px)//TILE_SIZE, int(self.py)//TILE_SIZE
        pcx,pcy,_,_=world_to_chunk(ptx,pty)
        active=[]
        for dx in range(-2,3):
            for dy in range(-2,3):
                ch=self.get_or_make_chunk(pcx+dx,pcy+dy)
                active.extend([e for e in ch.enemies if not e.get('dead')])
        self.enemies=active

    def ensure_safe_spawn(self):
        self.px, self.py = depenetrate_circle_against_walls(self, self.px, self.py, PLAYER_RADIUS)

    # ==========================
    # Input & update
    # ==========================
    def try_attack(self):
        if self.attack_cooldown<=0.0 and self.attack_timer<=0.0:
            self.attack_timer=ATTACK_TIME; self.attack_cooldown=ATTACK_COOLDOWN; self.attack_sweep_t=0.0

    def fire_bow(self):
        if self.bow_cd>0.0: return
        fx,fy=self.face_dx,self.face_dy
        if fx==0 and fy==0: fx,fy=0,1
        nx,ny=norm(fx,fy)
        self.projectiles.append({'type':'arrow','x':self.px+nx*18,'y':self.py+ny*18,
                                 'vx':nx*BOW_SPEED,'vy':ny*BOW_SPEED,'ttl':BOW_TTL})
        self.bow_cd=BOW_COOLDOWN

    def fire_magic(self):
        if self.magic_cd>0.0: return
        fx,fy=self.face_dx,self.face_dy
        if fx==0 and fy==0: fx,fy=0,1
        nx,ny=norm(fx,fy)
        self.projectiles.append({'type':'magic','x':self.px+nx*14,'y':self.py+ny*14,
                                 'vx':nx*MAGIC_SPEED,'vy':ny*MAGIC_SPEED,'ttl':MAGIC_TTL})
        self.magic_cd=MAGIC_COOLDOWN

    def try_dodge(self):
        if self.dodge_cd > 0.0: return
        fx,fy=self.face_dx,self.face_dy
        if fx==0 and fy==0: fx,fy=0,1
        nx,ny=norm(fx,fy)
        steps = DODGE_STEPS
        step_len = DODGE_DISTANCE / steps
        last_safe_x, last_safe_y = self.px, self.py
        self.dash_particles.clear()
        for i in range(1, steps+1):
            test_x = self.px + nx*step_len*i
            test_y = self.py + ny*step_len*i
            if rect_vs_walls(self, test_x, test_y, PLAYER_RADIUS):
                break
            last_safe_x, last_safe_y = test_x, test_y
            if i % max(1, steps//DODGE_PARTICLES) == 0:
                jitterx = rand.uniform(-4,4); jittery = rand.uniform(-4,4)
                self.dash_particles.append({'x': test_x + jitterx, 'y': test_y + jittery, 'ttl': 0.22})
        self.px, self.py = last_safe_x, last_safe_y
        self.hurt_timer = max(self.hurt_timer, DODGE_IFRAME)
        self.dodge_cd = DODGE_COOLDOWN

    def handle_input_play(self,dt):
        dx=dy=0
        sprint_intent=False
        for e in pygame.event.get():
            if e.type==pygame.QUIT: pygame.quit(); sys.exit(0)
            if e.type==pygame.KEYDOWN:
                if e.key==pygame.K_ESCAPE: self.state=STATE_PAUSED
                if e.key==pygame.K_q: pygame.quit(); sys.exit(0)
                if e.key==pygame.K_r: self.regen()
                if e.key==pygame.K_m: self.show_minimap=not self.show_minimap
                if e.key==pygame.K_SPACE: self.try_attack()
                if e.key==pygame.K_k: self.fire_bow()
                if e.key==pygame.K_l: self.fire_magic()
                if e.key==pygame.K_j: self.try_dodge()
        keys=pygame.key.get_pressed()
        if keys[pygame.K_LEFT] or keys[pygame.K_a]: dx-=1
        if keys[pygame.K_RIGHT] or keys[pygame.K_d]: dx+=1
        if keys[pygame.K_UP] or keys[pygame.K_w]: dy-=1
        if keys[pygame.K_DOWN] or keys[pygame.K_s]: dy+=1
        sprint_intent = keys[pygame.K_LSHIFT] or keys[pygame.K_RSHIFT]

        mag=math.hypot(dx,dy)
        if mag>0:
            dx,dy=dx/mag,dy/mag; self.face_dx,self.face_dy=dx,dy; self.walk_time+=dt
        else:
            self.walk_time=0.0

        can_sprint = sprint_intent and (self.stamina >= STAMINA_MIN_TO_SPRINT)
        self.is_sprinting = can_sprint
        if self.is_sprinting:
            self.stamina -= STAMINA_DRAIN * dt
            if self.stamina < 0: self.stamina = 0
        else:
            self.stamina += STAMINA_REGEN * dt
            if self.stamina > STAMINA_MAX: self.stamina = STAMINA_MAX

        speed_mult = PLAYER_SPRINT_MULT if self.is_sprinting else 1.0
        self.vx,self.vy=dx*PLAYER_SPEED*speed_mult, dy*PLAYER_SPEED*speed_mult

    def maybe_spawn_boss(self):
        if self.boss_spawned: return
        if self.kill_count < BOSS_KILL_THRESHOLD: return
        ptx, pty = int(self.px)//TILE_SIZE, int(self.py)//TILE_SIZE
        for r in range(6, 20):
            for dx in range(-r,r+1,2):
                for dy in (-r,r):
                    tx,ty=ptx+dx, pty+dy
                    if not is_blocking(self, tx, ty):
                        bx = tx*TILE_SIZE + TILE_SIZE//2
                        by = ty*TILE_SIZE + TILE_SIZE//2
                        self.boss = {'x': bx, 'y': by, 'hp': BOSS_HP, 'shot_cd': rand.uniform(*BOSS_SHOT_COOLDOWN)}
                        self.boss_spawned = True; return
            for dy in range(-r+1,r,2):
                for dx in (-r,r):
                    tx,ty=ptx+dx, pty+dy
                    if not is_blocking(self, tx, ty):
                        bx = tx*TILE_SIZE + TILE_SIZE//2
                        by = ty*TILE_SIZE + TILE_SIZE//2
                        self.boss = {'x': bx, 'y': by, 'hp': BOSS_HP, 'shot_cd': rand.uniform(*BOSS_SHOT_COOLDOWN)}
                        self.boss_spawned = True; return

    def update(self,dt):
        if self.state!=STATE_PLAYING: return
        if self.hurt_timer>0: self.hurt_timer-=dt
        if self.attack_cooldown>0: self.attack_cooldown-=dt
        if self.bow_cd>0: self.bow_cd-=dt
        if self.magic_cd>0: self.magic_cd-=dt
        if self.dodge_cd>0: self.dodge_cd-=dt

        if self.attack_timer>0:
            self.attack_timer-=dt
            dur=max(0.0001,ATTACK_TIME)
            self.attack_sweep_t=clamp(1.0-self.attack_timer/dur,0.0,1.0)
            self.resolve_attack_sweep()

        remaining=dt; max_step=1/120.0
        while remaining>1e-6:
            step=min(remaining,max_step); remaining-=step
            nx=self.px+self.vx*step
            if not rect_vs_walls(self,nx,self.py,PLAYER_RADIUS): self.px=nx
            ny=self.py+self.vy*step
            if not rect_vs_walls(self,self.px,ny,PLAYER_RADIUS): self.py=ny
            self.px, self.py = depenetrate_circle_against_walls(self, self.px, self.py, PLAYER_RADIUS, max_iters=2)

        lerp=1.0-math.exp(-CAM_LERP_SPEED*dt)
        self.cam_x+= (self.px-self.cam_x)*lerp
        self.cam_y+= (self.py-self.cam_y)*lerp

        ptx,pty=int(self.cam_x)//TILE_SIZE, int(self.cam_y)//TILE_SIZE
        pcx,pcy,_,_=world_to_chunk(ptx,pty)
        for dx in range(-1,2):
            for dy in range(-1,2):
                self.get_or_make_chunk(pcx+dx,pcy+dy)
        self.refresh_active_enemies()

        self.update_enemies(dt)
        self.update_boss(dt)
        self.update_projectiles(dt)
        self.update_enemy_projectiles(dt)

        ptxp,ptyp=int(self.px)//TILE_SIZE, int(self.py)//TILE_SIZE
        vis=compute_fov(self,ptxp,ptyp,FOV_RADIUS)
        for (tx,ty) in vis:
            cx,cy,lx,ly=world_to_chunk(tx,ty)
            self.get_or_make_chunk(cx,cy).explored[lx][ly]=True
        self.visible=vis

        kept=[]
        for ex in self.explosions:
            ex['t'] += dt
            if ex['t'] <= ex['dur']:
                for p in ex['parts']:
                    p['ttl'] -= dt
                    p['x'] += p['vx']*dt
                    p['y'] += p['vy']*dt
                ex['parts'] = [p for p in ex['parts'] if p['ttl']>0]
                kept.append(ex)
        self.explosions = kept

        for p in self.dash_particles:
            p['ttl']-=dt
        self.dash_particles=[p for p in self.dash_particles if p['ttl']>0]

        self.maybe_spawn_boss()

    def resolve_attack_sweep(self):
        fx,fy=self.face_dx,self.face_dy
        if fx==0 and fy==0: fx,fy=0,1
        for e in self.enemies:
            if e['dead'] or e['hp']<=0: continue
            dx=e['x']-self.px; dy=e['y']-self.py
            dist=math.hypot(dx,dy)
            if dist>ATTACK_RANGE+22: continue
            nvx,nvy=norm(dx,dy); dot=nvx*fx+nvy*fy
            ang=math.degrees(math.acos(clamp(dot,-1,1))) if -1<=dot<=1 else 180
            if ang<=ATTACK_ARC_DEG/2 and dist<=ATTACK_RANGE+16:
                e['hp']-=1
                e['x']+=nvx*8; e['y']+=nvy*8
                e['x'], e['y'] = self.enemy_depenetrate(e['x'], e['y'])
        if self.boss and self.boss['hp']>0:
            dx=self.boss['x']-self.px; dy=self.boss['y']-self.py
            dist=math.hypot(dx,dy)
            if dist<=ATTACK_RANGE+18:
                nvx,nvy=norm(dx,dy); dot=nvx*fx+nvy*fy
                ang=math.degrees(math.acos(clamp(dot,-1,1))) if -1<=dot<=1 else 180
                if ang<=ATTACK_ARC_DEG/2:
                    self.boss['hp']-=1
                    self.boss['x']+=nvx*6; self.boss['y']+=nvy*6
                    self.boss['x'], self.boss['y'] = depenetrate_circle_against_walls(self, self.boss['x'], self.boss['y'], PLAYER_RADIUS)

    def update_enemies(self,dt):
        for e in list(self.enemies):
            if e['dead']: continue
            if e['hp']<=0:
                e['dead']=True
                ch=self.get_or_make_chunk(e['cx'],e['cy'])
                if e in ch.enemies: ch.enemies.remove(e)
                self.kill_count+=1
                if self.kill_count%3==0:
                    self.hp=min(self.max_hp, self.hp+DMG_UNIT)
                continue
            to_px,to_py=self.px-e['x'], self.py-e['y']
            dx,dy=norm(to_px,to_py); spd=e['speed']
            try_x=e['x']+dx*spd*dt; try_y=e['y']+dy*spd*dt
            if not rect_vs_walls(self,try_x,e['y'],PLAYER_RADIUS): e['x']=try_x
            if not rect_vs_walls(self,e['x'],try_y,PLAYER_RADIUS): e['y']=try_y
            e['x'], e['y'] = self.enemy_depenetrate(e['x'], e['y'])
            if self.hurt_timer<=0:
                if math.hypot(e['x']-self.px,e['y']-self.py)<ENEMY_CONTACT_RANGE+PLAYER_RADIUS:
                    self.hp-=ENEMY_HIT_DAMAGE; self.hurt_timer=INVINCIBLE_TIME
                    kx,ky=norm(self.px-e['x'], self.py-e['y'])
                    self.px+=kx*12; self.py+=ky*12
                    self.px, self.py = depenetrate_circle_against_walls(self, self.px, self.py, PLAYER_RADIUS)
        if self.hp<=0 and self.state==STATE_PLAYING: self.state=STATE_GAMEOVER

    def enemy_depenetrate(self, ex, ey):
        return depenetrate_circle_against_walls(self, ex, ey, PLAYER_RADIUS, max_iters=2)

    # --- Boss ---
    def update_boss(self, dt):
        if not self.boss or self.boss['hp']<=0: return
        bx, by = self.boss['x'], self.boss['y']
        dx, dy = norm(self.px - bx, self.py - by)
        try_x = bx + dx * BOSS_SPEED * dt
        try_y = by + dy * BOSS_SPEED * dt
        if not rect_vs_walls(self, try_x, by, PLAYER_RADIUS): bx = try_x
        if not rect_vs_walls(self, bx, try_y, PLAYER_RADIUS): by = try_y
        bx, by = depenetrate_circle_against_walls(self, bx, by, PLAYER_RADIUS)
        self.boss['x'], self.boss['y'] = bx, by
        if self.hurt_timer<=0 and math.hypot(bx - self.px, by - self.py) < PLAYER_RADIUS + 18:
            self.hp -= BOSS_CONTACT_DAMAGE; self.hurt_timer = INVINCIBLE_TIME
            kx,ky = norm(self.px - bx, self.py - by)
            self.px += kx*18; self.py += ky*18
            self.px, self.py = depenetrate_circle_against_walls(self, self.px, self.py, PLAYER_RADIUS)
        self.boss['shot_cd'] -= dt
        if self.boss['shot_cd'] <= 0:
            vx, vy = norm(self.px - bx, self.py - by)
            self.enemy_projectiles.append({'x': bx, 'y': by, 'vx': vx*BOSS_SHOT_SPEED, 'vy': vy*BOSS_SHOT_SPEED, 'ttl': BOSS_SHOT_TTL})
            self.boss['shot_cd'] = rand.uniform(*BOSS_SHOT_COOLDOWN)

    # ---- Magic explosion ----
    def trigger_magic_explosion(self,x,y):
        parts=[]
        for i in range(26):
            ang = rand.uniform(0, math.tau)
            spd = rand.uniform(80, 180)
            ttl = rand.uniform(0.18, 0.35)
            parts.append({'x':x,'y':y,'vx':math.cos(ang)*spd,'vy':math.sin(ang)*spd,'ttl':ttl})
        self.explosions.append({'x':x,'y':y,'t':0.0,'dur':0.45,'parts':parts})
        for e in self.enemies:
            if e['dead'] or e['hp']<=0: continue
            d=math.hypot(e['x']-x, e['y']-y)
            if d<=MAGIC_AOE_RADIUS:
                e['hp']-=1
                nx,ny=norm(e['x']-x, e['y']-y)
                e['x']+=nx*MAGIC_KNOCKBACK; e['y']+=ny*MAGIC_KNOCKBACK
                e['x'], e['y'] = self.enemy_depenetrate(e['x'], e['y'])
        if self.boss and self.boss['hp']>0:
            d=math.hypot(self.boss['x']-x, self.boss['y']-y)
            if d<=MAGIC_AOE_RADIUS:
                self.boss['hp']-=1
                nx,ny=norm(self.boss['x']-x, self.boss['y']-y)
                self.boss['x']+=nx*MAGIC_KNOCKBACK; self.boss['y']+=ny*MAGIC_KNOCKBACK
                self.boss['x'], self.boss['y'] = depenetrate_circle_against_walls(self, self.boss['x'], self.boss['y'], PLAYER_RADIUS)

    def update_projectiles(self,dt):
        keep=[]
        for p in self.projectiles:
            p['ttl']-=dt
            nx=p['x']+p['vx']*dt; ny=p['y']+p['vy']*dt
            hit=False; explode=False
            tx,ty=int(nx)//TILE_SIZE, int(ny)//TILE_SIZE
            if is_blocking(self,tx,ty):
                hit=True; explode=(p['type']=='magic')
            if not hit:
                for e in self.enemies:
                    if e['dead'] or e['hp']<=0: continue
                    radius = MAGIC_HITBOX if p['type']=='magic' else 14
                    if math.hypot(e['x']-nx, e['y']-ny)<radius:
                        e['hp']-=1; hit=True; explode=(p['type']=='magic'); break
            if not hit and self.boss and self.boss['hp']>0:
                radius = MAGIC_HITBOX+2 if p['type']=='magic' else 18
                if math.hypot(self.boss['x']-nx, self.boss['y']-ny) < radius:
                    self.boss['hp'] -= 1; hit=True; explode=(p['type']=='magic')
            if not hit and p['ttl']<=0 and p['type']=='magic':
                explode=True; hit=True
            if explode: self.trigger_magic_explosion(nx,ny)
            if not hit and p['ttl']>0:
                p['x'],p['y']=nx,ny; keep.append(p)
        self.projectiles=keep

    def update_enemy_projectiles(self, dt):
        keep=[]
        for b in self.enemy_projectiles:
            b['ttl']-=dt
            nx=b['x']+b['vx']*dt; ny=b['y']+b['vy']*dt
            hit=False
            tx,ty=int(nx)//TILE_SIZE, int(ny)//TILE_SIZE
            if is_blocking(self,tx,ty): hit=True
            if not hit and math.hypot(nx - self.px, ny - self.py) < 12:
                if self.hurt_timer<=0:
                    self.hp -= DMG_UNIT
                    self.hurt_timer = INVINCIBLE_TIME
                hit=True
            if not hit and b['ttl']>0:
                b['x'], b['y'] = nx, ny; keep.append(b)
        self.enemy_projectiles = keep
        if self.hp<=0 and self.state==STATE_PLAYING: self.state=STATE_GAMEOVER

    # ==========================
    # Lighting (Lite)
    # ==========================
    def _get_light_surface(self, radius: int) -> pygame.Surface:
        """Cached radial gradient (center white -> base gray)."""
        radius = int(max(4, radius))
        if radius in self._light_cache:
            return self._light_cache[radius]
        size = radius * 2
        surf = pygame.Surface((size, size)).convert()
        surf.fill((LIGHT_BASE, LIGHT_BASE, LIGHT_BASE))
        cx = cy = radius
        rings = max(24, radius // 4)
        for i in range(rings, -1, -1):
            r = int(radius * (i / rings))
            t = i / max(1, rings)
            val = int(LIGHT_BASE + (255 - LIGHT_BASE) * (1.0 - t))
            pygame.draw.circle(surf, (val, val, val), (cx, cy), max(1, r))
        self._light_cache[radius] = surf
        return surf

    def _screen_pos(self, wx:float, wy:float):
        cam_tx=int(self.cam_x)//TILE_SIZE - VIEW_W//2
        cam_ty=int(self.cam_y)//TILE_SIZE - VIEW_H//2
        ox=int(self.cam_x)%TILE_SIZE; oy=int(self.cam_y)%TILE_SIZE
        sx = int(wx) - cam_tx*TILE_SIZE - ox
        sy = int(wy) - cam_ty*TILE_SIZE - oy
        return sx, sy

    def _collect_lights_lite(self):
        """Return a capped list of (world_x, world_y, screen_x, screen_y, radius)."""
        lights=[]
        # Player
        sx, sy = self._screen_pos(self.px, self.py)
        lights.append((self.px, self.py, sx, sy, LIGHT_PLAYER_RADIUS))
        # Boss
        if self.boss and self.boss['hp'] > 0:
            bx, by = self._screen_pos(self.boss['x'], self.boss['y'])
            lights.append((self.boss['x'], self.boss['y'], bx, by, LIGHT_BOSS_RADIUS))
        # Projectiles
        for p in self.projectiles:
            px, py = self._screen_pos(p['x'], p['y'])
            r = LIGHT_MAGIC_RADIUS if p['type'] == 'magic' else LIGHT_ARROW_RADIUS
            lights.append((p['x'], p['y'], px, py, r))
        # Explosions (bigger, fades)
        for ex in self.explosions:
            k = clamp(ex['t']/ex['dur'], 0.0, 1.0)
            base = MAGIC_AOE_RADIUS + LIGHT_EXPLOSION_EXTRA
            r = int(base * (0.6 + 0.4*(1.0 - k)))
            exs, exy = self._screen_pos(ex['x'], ex['y'])
            lights.append((ex['x'], ex['y'], exs, exy, r))
        # cap
        return lights[:LIGHT_MAX_LIGHTS]

    def _draw_occluded_light(self, lightmap_small, scale, wx, wy, sx, sy, radius):
        """
        Cheap occlusion: cast N rays in world; stop at first blocking tile.
        Fill a polygon on the small lightmap; do a few inset rings for soft edges.
        """
        if not LIGHT_OCCLUSION:
            g = self._get_light_surface(int(radius*scale))
            rect = g.get_rect(center=(int(sx*scale), int(sy*scale)))
            lightmap_small.blit(g, rect, special_flags=pygame.BLEND_RGBA_MAX)
            return

        N = LIGHT_RAYS
        step = LIGHT_STEP_PX
        angles = [i*(2*math.pi/N) for i in range(N)]
        pts = []
        for a in angles:
            dx, dy = math.cos(a), math.sin(a)
            dist = 0
            while dist < radius:
                dist += step
                tx = int((wx + dx*dist) // TILE_SIZE)
                ty = int((wy + dy*dist) // TILE_SIZE)
                if is_blocking(self, tx, ty):
                    dist -= step * 0.3
                    break
            px = (sx + dx*dist) * scale
            py = (sy + dy*dist) * scale
            pts.append((px, py))

        if len(pts) >= 3:
            pygame.draw.polygon(lightmap_small, (255,255,255), pts)

        rings = 3
        for i in range(1, rings+1):
            t = i / (rings+1)
            inset = 1.0 - 0.25*t
            edge_pts = []
            for (px, py), a in zip(pts, angles):
                cx = sx*scale + math.cos(a)*(radius*inset*scale)
                cy = sy*scale + math.sin(a)*(radius*inset*scale)
                ex = px*(1.0 - t) + cx*t
                ey = py*(1.0 - t) + cy*t
                edge_pts.append((ex, ey))
            col = 220 + int(35*(1.0 - t))  # 255→220
            if len(edge_pts) >= 3:
                pygame.draw.polygon(lightmap_small, (col,col,col), edge_pts)

    def _apply_lighting_lite(self):
        if not LIGHTING_ENABLED:
            return
        scale = LIGHTMAP_SCALE
        W = max(1, int(SCREEN_W*scale))
        H = max(1, int(SCREEN_H*scale))
        lm_small = pygame.Surface((W, H)).convert()
        lm_small.fill((LIGHT_BASE, LIGHT_BASE, LIGHT_BASE))

        lights = self._collect_lights_lite()
        for (wx, wy, sx, sy, r) in lights:
            self._draw_occluded_light(lm_small, scale, wx, wy, sx, sy, r)

        lightmap = pygame.transform.smoothscale(lm_small, (SCREEN_W, SCREEN_H))
        self.screen.blit(lightmap, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)

    # ==========================
    # Render
    # ==========================
    def draw_tile(self,tx:int,ty:int,sx:int,sy:int,ox:int,oy:int):
        cx,cy,lx,ly=world_to_chunk(tx,ty)
        ch=self.get_or_make_chunk(cx,cy)
        tile=ch.grid[lx][ly]
        pos=(sx*TILE_SIZE-ox, sy*TILE_SIZE-oy)
        if tile==WALL: self.screen.blit(ch.wall_tex[lx][ly],pos)
        elif tile==DOOR:
            self.screen.blit(ch.floor_tex[lx][ly],pos); self.screen.blit(self.tex.door_tex,pos)
        else: self.screen.blit(ch.floor_tex[lx][ly],pos)
        if (tx,ty) not in self.visible and ch.explored[lx][ly]:
            fog=pygame.Surface((TILE_SIZE,TILE_SIZE),pygame.SRCALPHA); fog.fill((0,0,0,140)); self.screen.blit(fog,pos)
        elif not ch.explored[lx][ly]:
            fog=pygame.Surface((TILE_SIZE,TILE_SIZE),pygame.SRCALPHA); fog.fill((0,0,0,220)); self.screen.blit(fog,pos)

    def draw_player(self,cam_tx:int,cam_ty:int,ox:int,oy:int):
        fx,fy=self.face_dx,self.face_dy
        dir_idx= (2 if abs(fx)>abs(fy) and fx>0 else 1) if abs(fx)>abs(fy) else (0 if fy>=0 else 3)
        frame=0 if (int(self.walk_time*8)%2)==0 else 1
        spr=self.tex.player_frames[(dir_idx,frame)]
        px=int(self.px)-cam_tx*TILE_SIZE - TILE_SIZE//2 - ox
        py=int(self.py)-cam_ty*TILE_SIZE - TILE_SIZE//2 - oy
        if self.hurt_timer>0 and int(self.hurt_timer*20)%2==0:
            tmp=spr.copy(); tmp.fill((255,80,80,120),None,pygame.BLEND_RGBA_ADD); self.screen.blit(tmp,(px,py))
        else: self.screen.blit(spr,(px,py))
        if self.attack_timer>0:
            ang=math.degrees(math.atan2(self.face_dy,self.face_dx))
            start=ang-ATTACK_ARC_DEG/2; cur=start + self.attack_sweep_t*ATTACK_ARC_DEG
            cx=px+TILE_SIZE//2; cy=py+TILE_SIZE//2
            ex=int(cx+math.cos(math.radians(cur))*ATTACK_RANGE)
            ey=int(cy+math.sin(math.radians(cur))*ATTACK_RANGE)
            pygame.draw.line(self.screen,WHITE,(cx,cy),(ex,ey),2)

    def draw_enemies(self,cam_tx:int,cam_ty:int,ox:int,oy:int):
        for e in self.enemies:
            if e['dead'] or e['hp']<=0: continue
            ex=int(e['x'])-cam_tx*TILE_SIZE - TILE_SIZE//2 - ox
            ey=int(e['y'])-cam_ty*TILE_SIZE - TILE_SIZE//2 - oy
            self.screen.blit(self.tex.slime_tex,(ex,ey))

    def draw_boss(self, cam_tx, cam_ty, ox, oy):
        if not self.boss or self.boss['hp']<=0: return
        phase = pygame.time.get_ticks() * 0.004
        wobble = (math.sin(phase)*0.06)+1.0
        bx=int(self.boss['x'])-cam_tx*TILE_SIZE - ox
        by=int(self.boss['y'])-cam_ty*TILE_SIZE - oy
        sh = pygame.Surface((72,30), pygame.SRCALPHA)
        pygame.draw.ellipse(sh, (0,0,0,90), (0,0,72,30))
        self.screen.blit(sh, (bx-36, by+22))
        body = pygame.Surface((96,96), pygame.SRCALPHA)
        pygame.draw.ellipse(body,(160,45,45),(8,16,80,60))
        pygame.draw.ellipse(body,(210,80,80),(12,20,72,52))
        pygame.draw.ellipse(body,(255,120,120,80),(18,24,60,44))
        pygame.draw.arc(body,(90,20,20),(8,16,80,60),0,math.pi,3)
        pygame.draw.circle(body,(255,220,220),(48-10,40),5)
        pygame.draw.circle(body,(255,220,220),(48+10,40),5)
        pygame.draw.circle(body,(255,60,60),(48-10,40),3)
        pygame.draw.circle(body,(255,60,60),(48+10,40),3)
        crown=pygame.Surface((96,40), pygame.SRCALPHA)
        pygame.draw.polygon(crown,(240,200,60),[(20,10),(30,0),(40,10)])
        pygame.draw.polygon(crown,(240,200,60),[(56,10),(66,0),(76,10)])
        pygame.draw.rect(crown,(200,170,50),(18,10,60,6))
        body_scaled = pygame.transform.smoothscale(body, (int(96*wobble), int(96*(2-wobble))))
        crown_scaled= pygame.transform.smoothscale(crown,(int(96*wobble), int(40*(2-wobble))))
        brect=body_scaled.get_rect(center=(bx,by))
        crect=crown_scaled.get_rect(midbottom=(bx, by-14))
        self.screen.blit(body_scaled, brect.topleft)
        self.screen.blit(crown_scaled, crect.topleft)

    def draw_projectiles(self,cam_tx:int,cam_ty:int,ox:int,oy:int):
        for p in self.projectiles:
            px=int(p['x'])-cam_tx*TILE_SIZE - ox
            py=int(p['y'])-cam_ty*TILE_SIZE - oy
            if p['type']=='arrow':
                ang=math.degrees(math.atan2(p['vy'],p['vx']))
                spr=pygame.transform.rotate(self.tex.arrow_tex,-ang)
                rect=spr.get_rect(center=(px,py)); self.screen.blit(spr,rect.topleft)
            else:
                glow = pygame.Surface((34,34), pygame.SRCALPHA)
                pygame.draw.circle(glow,(180,120,255,70),(17,17),16)
                self.screen.blit(glow,(px-17,py-17))
                self.screen.blit(self.tex.magic_tex,(px-8,py-8))
        for ex in self.explosions:
            self.draw_explosion(ex, cam_tx, cam_ty, ox, oy)

    def draw_enemy_projectiles(self, cam_tx, cam_ty, ox, oy):
        for b in self.enemy_projectiles:
            px=int(b['x'])-cam_tx*TILE_SIZE - ox
            py=int(b['y'])-cam_ty*TILE_SIZE - oy
            self.screen.blit(self.tex.orb_tex, (px-5, py-5))

    def draw_explosion(self, ex, cam_tx, cam_ty, ox, oy):
        x,y,t,dur = ex['x'], ex['y'], ex['t'], ex['dur']
        px,py = self._screen_pos(x,y)
        k = clamp(t/dur,0.0,1.0)
        r1 = int(MAGIC_AOE_RADIUS * k)
        r2 = int(MAGIC_AOE_RADIUS * (0.6 + 0.4*k))
        if k < 0.18:
            flash = pygame.Surface((int(MAGIC_AOE_RADIUS*2), int(MAGIC_AOE_RADIUS*2)), pygame.SRCALPHA)
            alpha = int(180*(1.0-k/0.18))
            pygame.draw.circle(flash,(210,180,255,alpha),(flash.get_width()//2,flash.get_height()//2), flash.get_width()//2)
            self.screen.blit(flash,(px-flash.get_width()//2, py-flash.get_height()//2))
        ring = pygame.Surface((r2*2+4, r2*2+4), pygame.SRCALPHA)
        pygame.draw.circle(ring,(255,255,255,160),(r2+2,r2+2), r1, 3)
        pygame.draw.circle(ring,(190,140,255,120),(r2+2,r2+2), r2, 2)
        self.screen.blit(ring,(px-r2-2, py-r2-2))
        for p in ex['parts']:
            alpha = int(255*clamp(p['ttl']/0.35,0.0,1.0))
            surf = pygame.Surface((6,6), pygame.SRCALPHA)
            pygame.draw.circle(surf, (220,200,255,alpha), (3,3), 3)
            sx,sy = self._screen_pos(p['x'], p['y'])
            self.screen.blit(surf, (sx-3, sy-3))

    def draw_dash_particles(self, cam_tx, cam_ty, ox, oy):
        for p in self.dash_particles:
            alpha = int(255 * clamp(p['ttl']/0.22, 0.0, 1.0))
            surf = pygame.Surface((8,8), pygame.SRCALPHA)
            pygame.draw.circle(surf, (200,200,255, alpha), (4,4), 3)
            px,py = self._screen_pos(p['x'], p['y'])
            self.screen.blit(surf, (px-4, py-4))

    def draw_ui(self):
        fps = self.clock.get_fps()
        fps_text = self.font.render(f"{fps:.0f} FPS", True, WHITE)
        self.screen.blit(fps_text, (SCREEN_W - fps_text.get_width() - 8, 4))

        info=f"HP:{self.hp:.1f}/{self.max_hp:.1f}  seed={self.seed}  kills={self.kill_count}"
        self.screen.blit(self.font.render(info,True,WHITE),(8,4))
        pad=6; x=8
        whole=int(self.hp); frac=self.hp - whole
        for i in range(int(self.max_hp)):
            if i < whole: s=self.tex.heart_full
            elif i==whole and frac>=0.5: s=self.tex.heart_half
            else: s=self.tex.heart_empty
            self.screen.blit(s,(x,24)); x+=s.get_width()+pad
        self.draw_stamina_bar(8, 24 + 24 + 6)
        self.draw_cooldown_hud()
        self.draw_boss_bar()

    def draw_stamina_bar(self, x, y):
        w, h = 240, 10
        pygame.draw.rect(self.screen, (40,40,60), (x, y, w, h))
        pct = clamp(self.stamina / STAMINA_MAX, 0.0, 1.0)
        fill = int(w * pct)
        col = GREEN if pct > 0.6 else YELLOW if pct > 0.25 else ORANGE
        pygame.draw.rect(self.screen, col, (x, y, fill, h))
        self.screen.blit(self.font.render("Stamina", True, WHITE), (x, y - 16))

    def draw_cooldown_hud(self):
        w,h=220,120; x=SCREEN_W-w-8; y=SCREEN_H-h-8
        pygame.draw.rect(self.screen,(20,20,25),(x,y,w,h)); pygame.draw.rect(self.screen,(200,200,210),(x,y,w,h),2)
        def item(i,name,now,total,color):
            ry=y+10+i*28; self.screen.blit(self.font.render(name,True,WHITE),(x+10,ry))
            bx,by,bw,bh=x+80, ry+4, w-90, 12
            pygame.draw.rect(self.screen,(60,60,80),(bx,by,bw,bh))
            rem=clamp(now,0.0,total); pct=1.0-(rem/total if total>0 else 0.0)
            pygame.draw.rect(self.screen,color,(bx,by,int(bw*pct),bh))
            txt=f"{rem:.1f}s" if rem>0 else "ready"
            self.screen.blit(self.font.render(txt,True,WHITE),(bx+bw-self.font.size(txt)[0],ry))
        item(0,"Sword",max(0.0,self.attack_cooldown),ATTACK_COOLDOWN,ORANGE)
        item(1,"Bow",max(0.0,self.bow_cd),BOW_COOLDOWN,YELLOW)
        item(2,"Magic",max(0.0,self.magic_cd),MAGIC_COOLDOWN,PURPLE)
        item(3,"Dodge",max(0.0,self.dodge_cd),DODGE_COOLDOWN,CYAN)

    def draw_boss_bar(self):
        if not self.boss_spawned: return
        total = BOSS_HP
        hp = 0 if not self.boss else max(0, self.boss['hp'])
        w = 420; h = 16
        x = SCREEN_W//2 - w//2
        y = 8 + 18
        pygame.draw.rect(self.screen, (40,20,20), (x, y, w, h))
        fill = int(w * (hp/total))
        pygame.draw.rect(self.screen, (200,60,60), (x, y, fill, h))
        label = self.font.render("BOSS", True, WHITE)
        self.screen.blit(label, (x + w//2 - label.get_width()//2, y - 16))

    # Menu / Pause / GameOver
    def draw_center_panel(self,lines,title=""):
        overlay=pygame.Surface((SCREEN_W,SCREEN_H),pygame.SRCALPHA); overlay.fill((0,0,0,180)); self.screen.blit(overlay,(0,0))
        if title:
            t=self.bigfont.render(title,True,ORANGE); self.screen.blit(t,(SCREEN_W//2-t.get_width()//2,SCREEN_H//2-120))
        base_y=SCREEN_H//2-60
        for i,(txt,sel) in enumerate(lines):
            col=YELLOW if sel else WHITE; s=self.bigfont.render(txt,True,col)
            self.screen.blit(s,(SCREEN_W//2-s.get_width()//2, base_y+i*34))

    def draw_menu(self):
        self.screen.fill(BLACK)
        t=self.bigfont.render("ROGUE DUNGEON — INFINITE",True,WHITE)
        self.screen.blit(t,(SCREEN_W//2-t.get_width()//2,100))
        items=["New Run","Continue"+("" if self.has_save else " (no save)"),"Quit"]
        lines=[(txt, idx==self.menu_sel) for idx,txt in enumerate(items)]
        self.draw_center_panel(lines)

    def draw_pause(self):
        self.draw_center_panel([("Resume",True),("Save & Continue",False),("Restart (New Seed)",False),("Main Menu",False)],"PAUSED")
        hint=self.font.render("[Enter] Resume  [S] Save  [R] Restart  [M] Menu  [Q] Quit",True,WHITE)
        self.screen.blit(hint,(SCREEN_W//2-hint.get_width()//2, SCREEN_H//2+100))

    def draw_gameover(self):
        self.draw_center_panel([("Game Over",True),("Press [Enter] for Menu",False)],"GAME OVER")

    # ==========================
    # Draw main
    # ==========================
    def draw(self):
        if self.state==STATE_MENU:
            self.draw_menu(); pygame.display.flip(); return
        cam_tx=int(self.cam_x)//TILE_SIZE - VIEW_W//2
        cam_ty=int(self.cam_y)//TILE_SIZE - VIEW_H//2
        ox=int(self.cam_x)%TILE_SIZE; oy=int(self.cam_y)%TILE_SIZE
        for sx in range(VIEW_W+1):
            for sy in range(VIEW_H+1):
                tx=cam_tx+sx; ty=cam_ty+sy
                self.draw_tile(tx,ty,sx,sy,ox,oy)
        self.draw_player(cam_tx,cam_ty,ox,oy)
        self.draw_enemies(cam_tx,cam_ty,ox,oy)
        self.draw_boss(cam_tx,cam_ty,ox,oy)
        self.draw_projectiles(cam_tx,cam_ty,ox,oy)
        self.draw_enemy_projectiles(cam_tx,cam_ty,ox,oy)
        self.draw_dash_particles(cam_tx,cam_ty,ox,oy)

        # >>> Apply Lite lighting
        self._apply_lighting_lite()

        self.draw_ui()
        if self.show_minimap: self.draw_minimap(cam_tx,cam_ty)
        if self.state==STATE_PAUSED: self.draw_pause()
        elif self.state==STATE_GAMEOVER: self.draw_gameover()
        pygame.display.flip()

    def draw_minimap(self,cam_tx:int,cam_ty:int):
        r=MM_RADIUS_TILES; w=h=(2*r+1)
        mm=pygame.Surface((w*MM_SCALE,h*MM_SCALE)); mm.fill(BLACK)
        ptx,pty=int(self.px)//TILE_SIZE, int(self.py)//TILE_SIZE
        for dx in range(-r,r+1):
            for dy in range(-r,r+1):
                tx,ty=ptx+dx, pty+dy
                cx,cy,lx,ly=world_to_chunk(tx,ty)
                ch=self.get_or_make_chunk(cx,cy)
                if ch.explored[lx][ly]:
                    c=(40,40,50) if ch.grid[lx][ly]==WALL else (120,120,140)
                    mm.fill(c,((dx+r)*MM_SCALE,(dy+r)*MM_SCALE,MM_SCALE,MM_SCALE))
        mm.fill(RED,(r*MM_SCALE,r*MM_SCALE,MM_SCALE,MM_SCALE))
        pygame.draw.rect(mm,YELLOW,((r-VIEW_W//2)*MM_SCALE,(r-VIEW_H//2)*MM_SCALE,VIEW_W*MM_SCALE,VIEW_H*MM_SCALE),1)
        pad=6
        box=pygame.Surface((mm.get_width()+2,mm.get_height()+2)); box.fill(WHITE)
        self.screen.blit(box,(SCREEN_W-mm.get_width()-pad-2, pad-2))
        self.screen.blit(mm,(SCREEN_W-mm.get_width()-pad, pad))

    # ==========================
    # State handlers & loop
    # ==========================
    def handle_menu_input(self):
        for e in pygame.event.get():
            if e.type==pygame.QUIT: pygame.quit(); sys.exit(0)
            if e.type==pygame.KEYDOWN:
                if e.key in (pygame.K_UP,pygame.K_w): self.menu_sel=(self.menu_sel-1)%3
                if e.key in (pygame.K_DOWN,pygame.K_s): self.menu_sel=(self.menu_sel+1)%3
                if e.key==pygame.K_RETURN:
                    if self.menu_sel==0: self.regen(); self.state=STATE_PLAYING
                    elif self.menu_sel==1:
                        if self.load_game(): self.state=STATE_PLAYING
                        else: self.regen(); self.state=STATE_PLAYING
                    elif self.menu_sel==2: pygame.quit(); sys.exit(0)
                if e.key==pygame.K_q: pygame.quit(); sys.exit(0)

    def handle_pause_input(self):
        for e in pygame.event.get():
            if e.type==pygame.QUIT: pygame.quit(); sys.exit(0)
            if e.type==pygame.KEYDOWN:
                if e.key==pygame.K_RETURN: self.state=STATE_PLAYING
                elif e.key==pygame.K_s: self.save_game()
                elif e.key==pygame.K_r: self.regen(); self.state=STATE_PLAYING
                elif e.key==pygame.K_m: self.state=STATE_MENU
                elif e.key==pygame.K_q: pygame.quit(); sys.exit(0)
                elif e.key==pygame.K_ESCAPE: self.state=STATE_PLAYING

    def handle_gameover_input(self):
        for e in pygame.event.get():
            if e.type==pygame.QUIT: pygame.quit(); sys.exit(0)
            if e.type==pygame.KEYDOWN:
                if e.key in (pygame.K_RETURN,pygame.K_ESCAPE): self.state=STATE_MENU
                if e.key==pygame.K_q: pygame.quit(); sys.exit(0)

    def run(self):
        while True:
            dt=self.clock.tick(60)/1000.0
            if self.state==STATE_MENU: self.handle_menu_input()
            elif self.state==STATE_PLAYING:
                self.handle_input_play(dt); self.update(dt)
            elif self.state==STATE_PAUSED: self.handle_pause_input()
            elif self.state==STATE_GAMEOVER: self.handle_gameover_input()
            self.draw()

if __name__=="__main__":
    try: Game().run()
    except KeyboardInterrupt:
        pygame.quit(); sys.exit(0)
